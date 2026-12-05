"""Apply a migration plan to a template checkout: commits on a new branch, never pushed.

:func:`apply_plan` refuses when the plan is blocked, the worktree has changes, HEAD is on
an ``adjusted/`` branch (git-annex), a file to rename or remove is an unlocked annexed
file, the branch exists, or the checkout is not the snapshot the plan was made from (the
refusal lists the files that differ). It then builds the commits with git plumbing, in a
temporary index, without touching HEAD or the worktree:

1. the names: renames (same mode and blob, so annex keys and link targets do not change),
   merges and removals, and ``.renames.tsv`` with their rows;
2. the content: the files written (hashed without filters, so they stay in git), the files
   deleted, ``.gitattributes``, and the final ``.renames.tsv``.

A commit that would change nothing is left out (a plan made again after a migration
renames nothing), and a plan that changes nothing is refused. The commits are checked
before any ref changes: their fingerprints are the plan's, annexed files keep their blobs,
only planned paths change, the renames tables pass the template action's checks, and the
last commit validates as the plan predicted. The branch is
then created (only if absent) and checked out; the worktree must be clean afterwards. Any
failure switches back and deletes the branch. With ``dry_run``, the commits are built in a
temporary object store and the repository is left as it was.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ..io import CommandError, run_git
from ..tree import GitTree, visible
from ..validate import validate_template
from .renames import check_fragment, dump_fragment
from .report import SCHEMA
from .snapshot import FRAGMENT, load_checkout

ZERO = '0' * 40
ANNEX_LINK = '120000'
TRAILER = 'Migration-Plan'
#: What each part of a plan is called in messages
LABELS = {'names': 'file names', 'content': 'metadata'}


class ApplyError(RuntimeError):
    """The plan cannot be applied to this checkout (nothing was changed)."""


@dataclass
class Applied:
    """What :func:`apply_plan` did."""

    branch: str
    commits: tuple[tuple[str, str], ...]
    """``(part, sha)`` of each commit made: ``names``, then ``content``."""
    dry_run: bool
    checks: list[str] = field(default_factory=list)


def load_plan(path: str | os.PathLike) -> tuple[dict, str]:
    """A plan.json and the sha256 of its bytes."""
    data = Path(path).read_bytes()
    doc = json.loads(data)
    if doc.get('schema') != SCHEMA:
        raise ApplyError(f'{path}: not a migration plan ({SCHEMA}).')
    return doc, hashlib.sha256(data).hexdigest()


def _git(repo: Path, *args: str, env: Mapping[str, str] | None = None, input=None) -> str:  # noqa: A002
    return run_git(repo, *args, env=env, input=input).decode()


def _ok(repo: Path, *args: str) -> bool:
    proc = subprocess.run(  # noqa: S603
        ['git', '-C', os.fspath(repo), *args], capture_output=True, check=False
    )
    return proc.returncode == 0


def _tree(repo: Path, treeish: str, env=None) -> dict[str, tuple[str, str]]:
    """``{path: (mode, sha)}`` of every blob of a tree."""
    out = {}
    for record in run_git(repo, 'ls-tree', '-r', '-z', '--full-tree', treeish, env=env).split(
        b'\0'
    ):
        if not record:
            continue
        meta, _, path = record.partition(b'\t')
        mode, kind, sha = meta.decode().split()
        if kind == 'blob':
            out[path.decode('utf-8', 'surrogateescape')] = (mode, sha)
    return out


def _differences(found: Mapping[str, tuple], planned: Mapping[str, tuple], n: int = 20) -> str:
    lines = []
    for path in sorted(set(found) | set(planned), key=str.encode):
        a, b = planned.get(path), found.get(path)
        if a != b:
            state = 'missing' if b is None else 'not in the plan' if a is None else 'changed'
            lines.append(f'  {path}: {state}')
    more = f'\n  ... and {len(lines) - n} more' if len(lines) > n else ''
    return '\n'.join(lines[:n]) + more


def _status(repo: Path) -> str:
    """Changes of tracked files (without refreshing the index: a dry run writes nothing)."""
    return run_git(
        repo, '--no-optional-locks', 'status', '--porcelain', '--untracked-files=no'
    ).decode()


def _refuse(doc: dict, repo: Path, branch: str) -> tuple[str, dict]:
    """Check that the plan applies to ``repo``; return HEAD's commit and the base tree."""
    if doc['status'] != 'ready':
        blocking = sum(f['blocking'] for f in doc['findings'])
        raise ApplyError(f'The plan is blocked: {blocking} findings need a decision.')
    if not _ok(repo, 'rev-parse', '--git-dir'):
        raise ApplyError(f'{repo} is not a git repository.')
    if _git(repo, 'rev-parse', '--show-object-format').strip() != 'sha1':
        raise ApplyError('The repository does not use SHA-1 object ids, as the plan does.')
    symbolic = subprocess.run(  # noqa: S603
        ['git', '-C', os.fspath(repo), 'symbolic-ref', '-q', 'HEAD'],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if symbolic.startswith('refs/heads/adjusted/'):
        raise ApplyError(f'HEAD is on {symbolic} (git-annex): switch to the real branch.')
    status = _status(repo)
    if status.strip():
        raise ApplyError(f'The worktree has changes; commit or stash them:\n{status.rstrip()}')
    if _ok(repo, 'rev-parse', '--verify', '--quiet', f'refs/heads/{branch}'):
        raise ApplyError(f'Branch {branch} exists already.')
    head = _git(repo, 'rev-parse', 'HEAD^{commit}').strip()
    snapshot = load_checkout(repo, head)
    if snapshot.fingerprint() != doc['base']['fingerprint']:
        found = {p: (e.size, e.md5) for p, e in snapshot.entries.items()}
        planned = {p: (size, md5) for p, size, md5, _ in doc['base']['manifest']}
        rows = (
            ''
            if list(map(list, snapshot.rows)) == doc['base']['rows']
            else ('\n  .renames.tsv: other rows')
        )
        raise ApplyError(
            'The checkout is not the snapshot the plan was made from (plan it again):\n'
            + _differences(found, planned)
            + rows
        )
    moved = [r['old'] for r in doc['names']['renames'] + doc['names']['merged']]
    moved += [r['old'] for r in doc['names']['removed']]
    tree = GitTree(repo, head)
    unlocked = [p for p in moved if tree.mode(p) != ANNEX_LINK and tree.is_annexed(p)]
    if unlocked:
        raise ApplyError(
            f'{len(unlocked)} files to rename or remove are unlocked annexed files '
            f'(e.g. {unlocked[0]}): lock them first (git annex lock).'
        )
    base = _tree(repo, head)
    created = {r['new'] for r in doc['names']['renames']} | {
        w['path'] for w in doc['content']['writes']
    }
    created |= {h['path'] for h in doc['content']['hidden']} | {FRAGMENT}
    in_way = sorted(
        p for p in created if p not in base and ((repo / p).exists() or (repo / p).is_symlink())
    )
    if in_way:
        raise ApplyError(f'Untracked files are in the way: {", ".join(in_way[:10])}.')
    return head, base


def _hash(repo: Path, texts: list[bytes], env: Mapping[str, str]) -> list[str]:
    """Write blobs (no filters: they stay in git, whatever .gitattributes says)."""
    if not texts:
        return []
    with tempfile.TemporaryDirectory(prefix='tfmgr-blobs-') as tmp:
        paths = []
        for i, data in enumerate(texts):
            path = Path(tmp) / str(i)
            path.write_bytes(data)
            paths.append(str(path))
        out = _git(
            repo,
            'hash-object',
            '-w',
            '--no-filters',
            '--stdin-paths',
            env=env,
            input=''.join(f'{p}\n' for p in paths).encode(),
        )
    return out.split()


def _index(repo: Path, records: list[tuple[str, str, str]], env: Mapping[str, str]) -> None:
    """Update the index: ``(mode, sha, path)``, mode ``0`` removes the path."""
    data = b''.join(
        (f'0 {ZERO}\t{path}' if mode == '0' else f'{mode} {sha}\t{path}').encode() + b'\0'
        for mode, sha, path in records
    )
    run_git(repo, 'update-index', '-z', '--index-info', input=data, env=env)


def _commit(repo: Path, parent: str, tree: str, message: str, env: Mapping[str, str]) -> str:
    return _git(
        repo, 'commit-tree', tree, '-p', parent, '-F', '-', env=env, input=message.encode()
    ).strip()


def _message(commit: dict, number: int, total: int, plan_sha: str) -> str:
    """A commit's message: numbered when the plan makes two, with the plan's trailer."""
    title = commit['title'] + (f' ({number}/{total})' if total > 1 else '')
    return f'{title}\n\n{commit["body"]}\n{TRAILER}: sha256:{plan_sha}\n'


def build_commits(
    doc: dict, repo: Path, head: str, base: Mapping[str, tuple[str, str]], plan_sha: str, env: dict
) -> tuple[tuple[str, str], ...]:
    """The commits of the plan on top of ``head`` (no ref changes), as ``(part, sha)``.

    A commit whose tree would be its parent's is left out; with none left, the plan is
    refused (:class:`ApplyError`).
    """
    names, content = doc['names'], doc['content']
    texts = [dump_fragment(tuple(r) for r in names['rows']).encode()]
    texts += [w['text'].encode() for w in content['writes']]
    texts += [h['text'].encode() for h in content['hidden']]
    texts.append(dump_fragment(tuple(r) for r in content['rows']).encode())
    shas = _hash(repo, texts, env)
    planned = [w['sha'] for w in content['writes']] + [h['sha'] for h in content['hidden']]
    if shas[1:-1] != planned:
        raise ApplyError("The blobs written are not the plan's (its text was changed?).")
    _git(repo, 'read-tree', head, env=env)
    trees = [_git(repo, 'rev-parse', f'{head}^{{tree}}', env=env).strip()]

    # 1. Names: removals first, so that a path can be freed and taken in one commit
    gone = [r['old'] for r in names['renames'] + names['merged']] + [
        r['old'] for r in names['removed']
    ]
    records = [('0', ZERO, p) for p in gone]
    records += [(*base[r['old']], r['new']) for r in names['renames']]
    if names['rows'] != doc['base']['rows']:
        records.append(('100644', shas[0], FRAGMENT))
    _index(repo, records, env)
    trees.append(_git(repo, 'write-tree', env=env).strip())

    # 2. Content
    middle = _tree(repo, trees[1], env)
    records = [('0', ZERO, p) for p in content['deleted']]
    for w, sha in zip(content['writes'], shas[1 : 1 + len(content['writes'])], strict=True):
        mode = middle.get(w['path'], ('100644',))[0]
        records.append(('100755' if mode == '100755' else '100644', sha, w['path']))
    for h in content['hidden']:
        records.append(('100644', h['sha'], h['path']))
    if content['rows'] != names['rows']:
        records.append(('100644', shas[-1], FRAGMENT))
    _index(repo, records, env)
    trees.append(_git(repo, 'write-tree', env=env).strip())

    made = [
        (commit, tree)
        for commit, tree, parent in zip(doc['commits'], trees[1:], trees[:-1], strict=True)
        if tree != parent
    ]
    if not made:
        raise ApplyError('The plan changes nothing in this checkout: there is nothing to apply.')
    out, parent = [], head
    for number, (commit, tree) in enumerate(made, 1):
        message = _message(commit, number, len(made), plan_sha)
        parent = _commit(repo, parent, tree, message, env)
        out.append((commit['part'], parent))
    return tuple(out)


def _validation(repo: Path, ref: str, name: str, env=None) -> list[list[str]]:
    issues = validate_template(GitTree(repo, ref, name=name, env=env), 'strict', 'metadata')
    return sorted(
        [i.code, i.severity, i.path or '', i.message]
        for i in issues
        if i.severity in ('error', 'warning')
    )


def check_commits(
    doc: dict, repo: Path, base: Mapping, commits: tuple[tuple[str, str], ...], env=None
) -> list[str]:
    """What :func:`apply_plan` checks on its commits (raises :class:`ApplyError`)."""
    second = commits[-1][1]
    done = []
    # The last commit is the result, even when the content commit was left out
    checked = [*commits[:-1], ('content', second)]
    for part, commit in checked:
        label = 'names' if part == 'names' else 'result'
        snap = load_checkout(repo, commit, env=env)
        if snap.fingerprint() != doc[part]['fingerprint']:
            raise ApplyError(f"The {label} commit is not the plan's ({snap.fingerprint()}).")
        tree = _tree(repo, commit, env)
        text = tree.get(FRAGMENT)
        if text is not None:
            data = run_git(repo, 'cat-file', 'blob', text[1], env=env).decode()
            problems = check_fragment(data, visible(tree))
            if problems:
                raise ApplyError(f'.renames.tsv of the {label} commit: {problems[0]}.')
    done.append(
        "fingerprints of both commits are the plan's"
        if len(commits) > 1
        else f"fingerprint of the {LABELS[commits[0][0]]} commit is the plan's"
    )
    final = _tree(repo, second, env)
    annexed = [r for r in doc['names']['renames'] if base[r['old']][0] == ANNEX_LINK]
    broken = [r['new'] for r in annexed if final.get(r['new']) != base[r['old']]]
    if broken:
        raise ApplyError(f'Annexed files lost their keys: {", ".join(broken[:5])}.')
    n = len(annexed)
    keep = 'file keeps its key' if n == 1 else 'files keep their keys'
    done.append(f'{n} renamed annexed {keep}')
    planned = {r['old'] for r in doc['names']['renames'] + doc['names']['merged']}
    planned |= {r['old'] for r in doc['names']['removed']} | {
        r['new'] for r in doc['names']['renames']
    }
    planned |= {w['path'] for w in doc['content']['writes']} | set(doc['content']['deleted'])
    planned |= {h['path'] for h in doc['content']['hidden']} | {FRAGMENT}
    changed = {p for p in set(base) | set(final) if base.get(p) != final.get(p)}
    if changed - planned:
        raise ApplyError(f'Unplanned changes: {", ".join(sorted(changed - planned)[:10])}.')
    n = len(changed)
    done.append(f'{n} {"path changes" if n == 1 else "paths change"}, all planned')
    if _validation(repo, second, doc['template'], env) != doc['validation']['after']:
        raise ApplyError('The result does not validate as the plan predicted.')
    done.append('the result validates as predicted')
    return done


def _objects(repo: Path, tmp: str) -> dict:
    """Environment for a temporary object store that reads the repository's objects."""
    store = _git(repo, 'rev-parse', '--git-path', 'objects').strip()
    store = str((repo / store).resolve()) if not os.path.isabs(store) else store
    return {'GIT_OBJECT_DIRECTORY': tmp, 'GIT_ALTERNATE_OBJECT_DIRECTORIES': store}


def _switch(repo: Path, target: str) -> None:
    run_git(repo, 'switch', '--quiet', target)


def apply_plan(
    doc: dict,
    repo: str | os.PathLike,
    *,
    plan_sha: str,
    branch: str | None = None,
    dry_run: bool = False,
) -> Applied:
    """Apply a plan (from :func:`load_plan`) to a checkout of its template."""
    repo = Path(repo)
    branch = branch or doc['branch']
    head, base = _refuse(doc, repo, branch)
    with tempfile.TemporaryDirectory(prefix='tfmgr-apply-') as tmp:
        env = {'GIT_INDEX_FILE': os.path.join(tmp, 'index')}
        if dry_run:
            os.mkdir(os.path.join(tmp, 'objects'))
            env |= _objects(repo, os.path.join(tmp, 'objects'))
        commits = build_commits(doc, repo, head, base, plan_sha, env)
        objects = {k: v for k, v in env.items() if k != 'GIT_INDEX_FILE'}
        checks = check_commits(doc, repo, base, commits, objects or None)
    if dry_run:
        return Applied(branch, commits, True, checks)
    original = subprocess.run(  # noqa: S603
        ['git', '-C', os.fspath(repo), 'symbolic-ref', '-q', '--short', 'HEAD'],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    tip = commits[-1][1]
    run_git(repo, 'update-ref', f'refs/heads/{branch}', tip, ZERO)
    try:
        _switch(repo, branch)
        if _git(repo, 'rev-parse', 'HEAD').strip() != tip:
            raise ApplyError(f"{branch} is not at the plan's commit after the switch.")
        status = _status(repo)
        if status.strip():
            raise ApplyError(f'The worktree is not clean after the switch:\n{status.rstrip()}')
    except (ApplyError, CommandError) as exc:
        problems = []
        try:
            run_git(
                repo,
                'switch',
                '--quiet',
                '--force',
                original or '--detach',
                *(() if original else (head,)),
            )
        except CommandError as again:
            problems.append(f'switching back failed: {again}')
        try:
            run_git(repo, 'branch', '-D', branch)
        except CommandError as again:
            problems.append(f'deleting {branch} failed: {again}')
        rolled = '; '.join(problems) or f'rolled back to {original or head[:12]}'
        raise ApplyError(f'{exc} ({rolled}).') from exc
    checks.append(f'{branch} checked out, worktree clean')
    return Applied(branch, commits, False, checks)


def verify_plan(doc: dict, repo: str | os.PathLike, ref: str = 'HEAD') -> list[str]:
    """Problems of a commit that should be the plan's result (e.g. a rebased branch)."""
    repo = Path(repo)
    snap = load_checkout(repo, ref)
    problems = []
    if snap.fingerprint() != doc['content']['fingerprint']:
        found = {p: (e.size, e.md5) for p, e in snap.entries.items()}
        planned = {p: (size, md5) for p, size, md5 in doc['content']['manifest']}
        problems.append(
            f"{ref} is not the plan's result:\n"
            + (_differences(found, planned) or '  .renames.tsv differs')
        )
    tree = _tree(repo, ref)
    if FRAGMENT in tree:
        data = run_git(repo, 'cat-file', 'blob', tree[FRAGMENT][1]).decode()
        problems += [f'.renames.tsv: {p}' for p in check_fragment(data, visible(tree))]
    if _validation(repo, ref, doc['template']) != doc['validation']['after']:
        problems.append(f'{ref} does not validate as the plan predicted.')
    return problems
