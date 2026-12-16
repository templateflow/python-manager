"""What a contribution changes in a template, and the checks of those changes (TF9xx).

A contribution is a pull request on ``templateflow/tpl-<label>``: its head commit, compared
with its base. Both are read from git (:class:`~tfmanager.tree.GitTree`), without a
checkout and without git-annex, so that a pull request from a fork is inspected without
running any of its code, and its annexed content is never downloaded.

- :func:`diff` lists the files the head adds, modifies, deletes and renames (a file whose
  content, or annex key, moved to another path), since the base.
- :func:`check` validates the head with every rule of :mod:`tfmanager.validate`, and the
  changes with TF901 to TF906.
- :func:`report` gives the contribution report, ``contribution.json`` (schema
  :data:`SCHEMA`).

The report holds:

``schema``, ``tfmanager``
    1, and the version of tfmanager that wrote it.
``repo``, ``template``
    The repository (``owner/name`` in GitHub Actions) and the template (``tpl-<label>``).
``base``, ``head``
    ``{ref, sha}``: the references given, and the commits compared. The base's commit is
    the merge base of the two references (as GitHub compares a pull request), or the
    base itself when there is none.
``files``
    ``{added, modified, deleted, renamed}``: paths, and ``{from, to}`` for renames.
``annexed``
    The annexed files whose content is new (a key the base does not have):
    ``{path, key, size, on_templateflow_gin, on_source}``. ``on_templateflow_gin`` says
    whether TemplateFlow's GIN repository of the template serves the key, and
    ``on_source`` is the first GIN repository recorded in the head's ``git-annex`` branch
    that serves it (``null`` when none does). Both are ``null`` when the network was not
    used.
``renames``
    The rows that the head adds to ``.renames.tsv``: ``{old_path, new_path}``.
``validation``
    ``{ruleset, mode, level, summary, issues}``, as ``tfmgr validate --format json``
    writes them, TF9xx included, and ``skipped``: the codes of the rules not checked
    (TF904 for a head from the template's own repository, TF906 without the network).
``generated_up_to_date``
    Whether ``tfmgr generate`` would change nothing in the head.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .annex.remote import TEMPLATEFLOW_GIN, gin_object_url, key_from_target, parse_key
from .io import CommandError, run_git
from .migrate.renames import check_fragment
from .tree import GitTree, visible
from .validate.core import Context, Issue, run_checks, sort_issues

SCHEMA = 1
#: Files of a template that TemplateFlow maintains (TF904)
MAINTAINED_DIRS = ('.github/', '.datalad/')
MAINTAINED_FILES = ('.gitattributes',)
RENAMES = '.renames.tsv'
CHANGES = 'CHANGES'
#: Files that stay in git whatever their content (the templates' ``.gitattributes``)
TEXT_SUFFIXES = ('.json', '.tsv')
#: Files that go to the annex whatever their content
ANNEX_SUFFIXES = ('.gii',)
#: Bytes read to tell a binary file from text (git's own test: a NUL byte among them)
SNIFF_BYTES = 8000
#: The git-annex backend of every template
BACKEND = 'MD5E'

#: Whether a URL serves a key: ``reach(url, key)`` is true when it does, and may have a
#: ``reason`` (:class:`tfmanager.annex.fetch.Presence`)
Reach = Callable[[str, str], object]
#: Seconds to wait before asking again the repositories whose answer was a server error,
#: a rate limit or a network failure, when no repository served the key (TF906)
REACH_RETRY_DELAYS = (1, 3)
#: Reasons of :func:`tfmanager.annex.head` worth another try
_TRANSIENT = re.compile(r'^(HTTP (5[0-9]{2}|429) from \S+|\S+ does not resolve|\S+: .*)$')


def _transient(answer: object) -> bool:
    """Whether an answer of ``reach`` is a failure worth another try.

    >>> from tfmanager.annex import Presence
    >>> _transient(Presence('u', False, 'HTTP 500 from gin.g-node.org'))
    True
    >>> _transient(Presence('u', False, 'gin.g-node.org: [Errno 111] Connection refused'))
    True
    >>> _transient(Presence('u', False, 'HTTP 404 from gin.g-node.org'))
    False
    >>> _transient(Presence('u', False, '12 bytes, the annex key says 1100'))
    False
    """
    return not answer and bool(_TRANSIENT.match(getattr(answer, 'reason', '') or ''))


class ContributionError(ValueError):
    """The contribution cannot be read (unknown commit, no template)."""


def resolve(repo: str | os.PathLike, ref: str) -> str:
    """The commit that ``ref`` names in ``repo``."""
    if not ref or ref.startswith('-'):
        raise ContributionError(f'Not a git reference: {ref!r}.')
    try:
        out = run_git(repo, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}')
    except CommandError as exc:
        raise ContributionError(f'{ref}: no such commit in {repo}.') from exc
    return out.decode().strip()


def merge_base(repo: str | os.PathLike, base: str, head: str) -> str:
    """The merge base of two commits, or ``base`` when they have none (or the clone is
    too shallow to find it)."""
    try:
        return run_git(repo, 'merge-base', base, head).decode().strip() or base
    except CommandError:
        return base


def template_name(repo: str | os.PathLike, commit: str) -> str:
    """``tpl-<label>``: the name of the repository's directory, or else the
    ``Identifier`` of the template_description.json of ``commit``."""
    dirname = Path(repo).resolve().name
    if dirname.startswith('tpl-'):
        return dirname
    data = GitTree(repo, commit, name='tpl-').read_bytes('template_description.json')
    try:
        label = json.loads(data or b'').get('Identifier')
    except (ValueError, AttributeError):
        label = None
    if not isinstance(label, str) or not re.fullmatch(r'[A-Za-z0-9]+', label):
        raise ContributionError(
            f'Cannot tell which template {repo} holds: clone it as tpl-<label>, or give its '
            'template_description.json an Identifier.'
        )
    return f'tpl-{label}'


def annex_key(tree: GitTree, path: str) -> str | None:
    """The annex key of an annexed file (a symbolic link or a pointer file)."""
    if not tree.is_annexed(path):
        return None
    target = tree.link_target(path)
    return key_from_target(target if target is not None else tree.read_bytes(path))


def _content(tree: GitTree, path: str) -> tuple[str, str]:
    """What a file holds: its annex key, or its blob."""
    key = annex_key(tree, path)
    if key is not None:
        return 'annex', key
    entry = tree.entry(path)
    return 'git', entry[1] if entry else ''


def _changed(old: GitTree, new: GitTree, path: str) -> bool:
    if _content(old, path) != _content(new, path):
        return True
    # A file in git whose mode changed (an executable script); annexed files keep their key
    return not new.is_annexed(path) and old.mode(path) != new.mode(path)


@dataclass
class Diff:
    """The changes of a contribution: from ``base`` to ``head``."""

    base: GitTree
    head: GitTree
    base_ref: str
    head_ref: str
    added: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    renamed: list[tuple[str, str]] = field(default_factory=list)
    """``(old path, new path)`` of files whose content moved."""

    @property
    def removed(self) -> list[str]:
        """Paths of the base that the head does not have (deleted or renamed)."""
        return sorted([*self.deleted, *(old for old, _ in self.renamed)])

    @property
    def written(self) -> list[str]:
        """Paths of the head that are new or changed (added, modified, or renamed to)."""
        return sorted([*self.added, *self.modified, *(new for _, new in self.renamed)])

    def __bool__(self) -> bool:
        return bool(self.added or self.modified or self.deleted or self.renamed)


def diff(repo: str | os.PathLike, base: str, head: str, name: str | None = None) -> Diff:
    """The changes of ``head`` since ``base`` (their merge base), in a template's repository.

    A file deleted from one path and added at another with the same content (the same
    annex key, or the same blob) is renamed. Files are those of
    :class:`~tfmanager.tree.GitTree`: symbolic links that are not annexed files, and
    submodules, are left out.
    """
    head_sha = resolve(repo, head)
    base_sha = merge_base(repo, resolve(repo, base), head_sha)
    name = name or template_name(repo, head_sha)
    old, new = GitTree(repo, base_sha, name=name), GitTree(repo, head_sha, name=name)
    before, after = set(old.files()), set(new.files())
    result = Diff(base=old, head=new, base_ref=base, head_ref=head)
    result.modified = sorted(p for p in before & after if _changed(old, new, p))
    fresh: dict[tuple[str, str], list[str]] = {}
    for path in sorted(after - before):
        fresh.setdefault(_content(new, path), []).append(path)
    for path in sorted(before - after):
        moved = fresh.get(_content(old, path))
        if moved:
            result.renamed.append((path, moved.pop(0)))
        else:
            result.deleted.append(path)
    result.added = sorted(p for paths in fresh.values() for p in paths)
    return result


@dataclass
class Annexed:
    """An annexed file whose content is new, and where it can be downloaded from."""

    path: str
    key: str
    size: int | None
    on_templateflow_gin: bool | None = None
    on_source: str | None = None


def new_annexed(changes: Diff) -> list[Annexed]:
    """The annexed files of the head whose key the base does not have."""
    known = {annex_key(changes.base, p) for p in changes.base.files()}
    found = []
    for path in changes.written:
        key = annex_key(changes.head, path)
        if key is not None and key not in known:
            parsed = parse_key(key)
            found.append(Annexed(path, key, parsed.size if parsed else None))
    return found


def _rows(text: str | None) -> dict[str, str]:
    """``{old_path: new_path}`` of a ``.renames.tsv`` (malformed lines are left out)."""
    rows = {}
    for line in (text or '').splitlines()[1:]:
        cells = line.rstrip('\r').split('\t')
        if len(cells) == 2 and all(cells):
            rows[cells[0]] = cells[1]
    return rows


def added_rows(changes: Diff) -> list[tuple[str, str]]:
    """The rows of ``.renames.tsv`` that the head adds or changes."""
    before = _rows(changes.base.read_text(RENAMES))
    after = _rows(changes.head.read_text(RENAMES))
    return sorted((old, new) for old, new in after.items() if before.get(old) != new)


def _check_renames(ctx: Context, changes: Diff) -> None:
    """TF901: removed paths have a row in ``.renames.tsv``, and the table is consistent."""
    text = changes.head.read_text(RENAMES)
    rows = _rows(text)
    moved = dict(changes.renamed)
    for path in visible(changes.removed):
        if path in rows:
            continue
        target = moved.get(path)
        what = f'Renamed to {target}' if target else 'Removed'
        ctx.report(
            'TF901',
            path,
            f'{what}, and {RENAMES} has no row for it.',
            suggestion=f'{path}\t{target or "n/a"}',
        )
    touched = RENAMES in changes.added or RENAMES in changes.modified
    if text is not None and touched:
        for problem in check_fragment(text, changes.head.files()):
            ctx.report('TF901', RENAMES, f'Line {problem}.')
    elif text is None and RENAMES in changes.removed:
        ctx.report('TF901', RENAMES, 'Removed: the table must keep every row.')


def _check_storage(ctx: Context, changes: Diff) -> None:
    """TF902 (binary files in git) and TF903 (annex keys other than MD5E)."""
    head = changes.head
    for path in visible(changes.added + changes.modified):
        if head.is_annexed(path):
            key = annex_key(head, path)
            parsed = parse_key(key) if key else None
            if parsed is None or parsed.backend != BACKEND:
                ctx.report('TF903', path, f'Annexed with the key {key or "(unreadable)"}.')
            continue
        if path.endswith(TEXT_SUFFIXES):
            continue
        if path.endswith(ANNEX_SUFFIXES):
            ctx.report('TF902', path, 'A GIFTI file in git: GIFTI files go to the annex.')
            continue
        data = head.read_bytes(path)
        if data is None:
            size = (head.entry(path) or ('', '', 0))[2]
            ctx.report('TF902', path, f'{size / 2**20:.0f} MiB in git.')
        elif b'\0' in data[:SNIFF_BYTES]:
            ctx.report('TF902', path, 'A binary file in git.')


def _maintained(path: str) -> bool:
    return path in MAINTAINED_FILES or path.startswith(MAINTAINED_DIRS)


def _check_maintained(ctx: Context, changes: Diff) -> None:
    """TF904: changes to files TemplateFlow maintains."""
    found = [(p, 'Added') for p in changes.added]
    found += [(p, 'Modified') for p in changes.modified]
    found += [(p, 'Deleted') for p in changes.deleted]
    for old, new in changes.renamed:
        found += [(old, f'Renamed to {new}'), (new, f'Renamed from {old}')]
    for path, what in sorted(found):
        if _maintained(path):
            ctx.report('TF904', path, f'{what}.')


def _check_changes(ctx: Context, changes: Diff) -> None:
    """TF905: a contribution that changes the template adds an entry to CHANGES."""
    if not any(not _maintained(p) for p in [*changes.written, *changes.removed]):
        return
    before = Counter((changes.base.read_text(CHANGES) or '').splitlines())
    after = Counter((changes.head.read_text(CHANGES) or '').splitlines())
    new = [line for line in (after - before) if line.strip()]
    if not new:
        ctx.report('TF905', CHANGES, 'No new entry.')


def _check_reach(
    ctx: Context, changes: Diff, annexed: list[Annexed], sources: Iterable[str], reach: Reach
) -> None:
    """TF906: the content of new keys is served by TemplateFlow's GIN or a source GIN.

    When no repository serves a key, those whose answer was a server error or a network
    failure are asked again after each of ``REACH_RETRY_DELAYS``. (GIN answers 500 for a
    key it does not hold, so a key that a repository serves is not asked again.)
    """
    own = f'{TEMPLATEFLOW_GIN}/{changes.head.name}'
    # Any GIN repository of remote.log but TemplateFlow's, whatever the remote's name
    sources = [s for s in dict.fromkeys(sources) if s.lower() != own.lower()]
    answers: dict[tuple[str, str], object] = {}

    def ask(repo: str, key: str) -> object:
        if (repo, key) not in answers:
            answers[(repo, key)] = reach(gin_object_url(repo, key), key)
        return answers[(repo, key)]

    for item in annexed:
        for delay in (0, *REACH_RETRY_DELAYS):
            if delay:
                again = [r for r in (own, *sources) if _transient(answers[(r, item.key)])]
                if not again:
                    break
                time.sleep(delay)
                for repo in again:
                    del answers[(repo, item.key)]
            item.on_templateflow_gin = bool(ask(own, item.key))
            item.on_source = next((s for s in sources if ask(s, item.key)), None)
            if item.on_templateflow_gin or item.on_source:
                break
        if item.on_templateflow_gin or item.on_source:
            continue
        reasons = []
        for repo in (own, *sources):
            why = getattr(ask(repo, item.key), 'reason', '') or 'absent'
            reasons.append(f'{repo.removeprefix("https://")}: {why}')
        recorded = '' if sources else ' (the git-annex branch records no GIN repository)'
        ctx.report('TF906', item.path, f'Not served{recorded}: {"; ".join(reasons)}.')


@dataclass
class Result:
    """A contribution, checked."""

    changes: Diff
    mode: str
    level: str
    issues: list[Issue]
    annexed: list[Annexed]
    generated: list | None
    """The changes ``tfmgr generate`` would make (``None``: the files cannot be generated)."""
    skipped: list[str] = field(default_factory=list)
    """Codes of the rules not checked."""


def check(
    changes: Diff,
    mode: str = 'auto',
    level: str = 'metadata',
    *,
    annex_ref: str = 'git-annex',
    reach: Reach | None = None,
    same_repo: bool = False,
) -> Result:
    """Validate the head of a contribution, and its changes (TF901 to TF906).

    Parameters
    ----------
    changes
        The contribution (:func:`diff`).
    mode, level
        As :func:`tfmanager.validate.validate_template`.
    annex_ref
        The ``git-annex`` branch of the head (as fetched from the contributor's fork),
        whose ``remote.log`` names the GIN repositories that hold its content.
    reach
        ``reach(url, key)``, true when ``url`` serves ``key``; ``None`` skips TF906 (no
        network). Use :func:`tfmanager.annex.head` to ask the servers.
    same_repo
        The head is a branch of the template's own repository, which only maintainers
        push to: TF904 (changes to the files TemplateFlow maintains) is not checked.

    """
    from .annex.remote import read_annex_branch
    from .generate import GenerateError, pending_tree, template_outputs

    ctx = Context(tree=changes.head, mode=mode, level=level)
    run_checks(ctx)
    _check_renames(ctx, changes)
    _check_storage(ctx, changes)
    skipped = []
    if same_repo:
        skipped.append('TF904')
    else:
        _check_maintained(ctx, changes)
    _check_changes(ctx, changes)
    annexed = new_annexed(changes)
    if reach is None:
        skipped.append('TF906')
    elif annexed:
        sources = read_annex_branch(changes.head.repo, annex_ref).gin_repos
        _check_reach(ctx, changes, annexed, sources, reach)
    try:
        generated = pending_tree(changes.head, template_outputs(changes.head))
    except GenerateError:
        generated = None
    return Result(changes, ctx.mode, level, ctx.issues, annexed, generated, skipped)


def report(result: Result, repo: str | None = None) -> dict:
    """The contribution report (``contribution.json``, schema :data:`SCHEMA`)."""
    from . import __version__
    from .ruleset import load_ruleset
    from .validate.report import summary

    changes = result.changes
    return {
        'schema': SCHEMA,
        'tfmanager': __version__,
        'repo': repo or os.getenv('GITHUB_REPOSITORY') or changes.head.repo.resolve().name,
        'template': changes.head.name,
        'base': {'ref': changes.base_ref, 'sha': changes.base.treeish},
        'head': {'ref': changes.head_ref, 'sha': changes.head.treeish},
        'files': {
            'added': changes.added,
            'modified': changes.modified,
            'deleted': changes.deleted,
            'renamed': [{'from': old, 'to': new} for old, new in changes.renamed],
        },
        'annexed': [asdict(item) for item in result.annexed],
        'renames': [{'old_path': old, 'new_path': new} for old, new in added_rows(changes)],
        'validation': {
            'ruleset': load_ruleset().version,
            'mode': result.mode,
            'level': result.level,
            'summary': summary(result.issues),
            'issues': [i.as_dict() for i in sort_issues(result.issues)],
            'skipped': result.skipped,
        },
        'generated_up_to_date': result.generated == [],
    }


def validate_ref(
    repo: str | os.PathLike, ref: str, mode: str = 'auto', level: str = 'metadata'
) -> tuple[list[Issue], dict]:
    """Validate the template as a commit of its repository records it (no checkout)."""
    from .ruleset import load_ruleset

    commit = resolve(repo, ref)
    ctx = Context(
        tree=GitTree(repo, commit, name=template_name(repo, commit)), mode=mode, level=level
    )
    issues = run_checks(ctx)
    meta = {
        'ruleset': load_ruleset().version,
        'bids': load_ruleset().bids_version,
        'mode': ctx.mode,
        'level': level,
    }
    return issues, meta


__all__ = [
    'SCHEMA',
    'Annexed',
    'ContributionError',
    'Diff',
    'Result',
    'check',
    'diff',
    'report',
    'validate_ref',
]
