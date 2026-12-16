"""tfmgr migrate plan, apply and verify, on git repositories whose annexed files are links."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path, PurePosixPath

import pytest
from click.testing import CliRunner

from tfmanager.cli import cli
from tfmanager.io import CommandError
from tfmanager.migrate import apply as applying
from tfmanager.migrate import report
from tfmanager.migrate.apply import ApplyError, apply_plan, load_plan, verify_plan
from tfmanager.migrate.report import PR_LIMIT, SCHEMA, blob_sha, pr_md
from tfmanager.migrate.snapshot import load_checkout, load_v2_zip
from tfmanager.tables import dump_json
from tfmanager.tests.conftest import LICENSE, README, description

T = 'tpl-Test'
DATE = '2026-12-05'
BRANCH = 'migrate/2.0.0'
MID = f'{T}_den-32k_hemi-L_midthickness.surf.gii'
SPHERE = f'{T}_den-32k_hemi-L_sphere.surf.gii'
SIDECAR = f'{T}_den-32k_hemi-L_midthickness.json'
TEXT = {
    'template_description.json': dump_json(description(res=None)),
    'LICENSE': LICENSE,
    'README.md': README,
    'CHANGES': '2.0.0: first release\n',
    # Renamed (R99), and its reference follows the renames (T05): its old name is frozen
    SIDECAR: json.dumps({'Sources': [f'bids::{T}/{SPHERE}']}) + '\n',
    '.gitattributes': '* annex.backend=MD5E\n',
    '.github/workflows/ci.yml': 'on: push\n',
}
ANNEXED = {
    MID: b'midthickness',
    SPHERE: b'sphere',  # renamed onto a file with the same bytes: merged (R22)
    f'{T}_hemi-L_den-32k_sphere.surf.gii': b'sphere',
    f'{T}_hemi-R_den-32k_sphere.surf.gii': b'right sphere',
}


def _key(path: str, data: bytes) -> str:
    ext = ''.join(PurePosixPath(path).suffixes[-2:])
    return f'MD5E-s{len(data)}--{hashlib.md5(data).hexdigest()}{ext}'


def _link(root: Path, path: str, key: str) -> None:
    """An annexed file as git-annex stores it: a link to its key (content absent)."""
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    os.symlink('../' * path.count('/') + f'.git/annex/objects/Xx/Yy/{key}/{key}', target)


def _commit_all(root: Path, git, message: str) -> None:
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', message)


@pytest.fixture
def repo(tmp_path, git):
    root = tmp_path / 'checkouts' / T
    root.mkdir(parents=True)
    git(root, 'init', '-q', '-b', 'master')
    for path, text in TEXT.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    for path, data in ANNEXED.items():
        _link(root, path, _key(path, data))
    _commit_all(root, git, 'Template')
    return root


def _plan(source, out, *args):
    return CliRunner().invoke(
        cli,
        ['migrate', 'plan', '-t', T, '--source', str(source), '-o', str(out), '--date', DATE]
        + list(args),
    )


@pytest.fixture
def plan(repo, tmp_path):
    result = _plan(repo, tmp_path / 'plans')
    assert result.exit_code == 0, result.output
    return tmp_path / 'plans' / T / 'plan.json'


def _state(root: Path, git) -> tuple:
    """What a refused or rolled-back apply leaves as it was: HEAD, refs and the worktree."""
    return (
        git(root, 'symbolic-ref', 'HEAD'),
        git(root, 'rev-parse', 'HEAD'),
        git(root, 'for-each-ref', '--format=%(refname) %(objectname)'),
        git(root, 'status', '--porcelain'),
    )


def _files(root: Path) -> dict:
    """Every file under ``root`` (``.git`` included): its bytes, or a link's target."""
    out = {}
    for parent, _, names in os.walk(root):
        for name in names:
            path = Path(parent, name)
            out[path] = os.readlink(path) if path.is_symlink() else path.read_bytes()
    return out


def test_documents(plan):
    doc, _ = load_plan(plan)
    assert (doc['schema'], doc['status'], doc['flip']) == (SCHEMA, 'ready', True)
    assert [r['old'] for r in doc['names']['merged']] == [SPHERE]
    assert [w['kind'] for w in doc['content']['writes']] == ['changed', 'frozen']
    for item in doc['content']['writes'] + doc['content']['hidden']:
        assert blob_sha(item['text'].encode()) == item['sha']
    assert [(c['part'], c['title']) for c in doc['commits']] == [
        ('names', 'migrate(2.0): file names of TemplateFlow 2.0'),
        ('content', 'migrate(2.0): metadata of TemplateFlow 2.0'),
    ]
    folder = plan.parent
    assert (folder / 'renames.tsv').read_text().splitlines()[1:] == [
        '\t'.join(row) for row in doc['content']['rows']
    ]
    text = (folder / 'plan.md').read_text()
    for heading in ('## Renames', '## Content', '## .renames.tsv'):
        assert heading in text
    assert f'tfmgr migrate apply {T}/plan.json' in text
    body = (folder / 'pr.md').read_text()
    assert len(body) <= PR_LIMIT
    # Under a smaller limit, the content table loses rows (plan.md has them all)
    short = pr_md(doc, limit=len(body) - 1)
    assert '... and 1 more file' in short
    with pytest.raises(ValueError, match='exceeds'):
        pr_md(doc, limit=100)


def test_scripts(repo, git, tmp_path):
    """plan.md and pr.md list the scripts, kept as they are, with the old names they use."""
    assert _plan(repo, tmp_path / 'none').exit_code == 0
    assert '## Scripts' not in (tmp_path / 'none' / T / 'plan.md').read_text()
    (repo / 'scripts').mkdir()
    (repo / 'scripts' / 'sidecar.py').write_text(f"path = '{SIDECAR}'\n")
    (repo / 'scripts' / 'run.sh').write_text('python sidecar.py\n')
    _commit_all(repo, git, 'Scripts')
    assert _plan(repo, tmp_path / 'plans').exit_code == 0
    doc, _ = load_plan(tmp_path / 'plans' / T / 'plan.json')
    new = next(r['new'] for r in doc['names']['renames'] if r['old'] == SIDECAR)
    assert doc['scripts'] == [
        {'path': 'scripts/run.sh', 'read': True, 'names': []},
        {
            'path': 'scripts/sidecar.py',
            'read': True,
            'names': [{'line': 1, 'old': SIDECAR, 'new': new}],
        },
    ]
    row = f'| `scripts/sidecar.py` | l.1 `{SIDECAR}` → `{new}` |'
    for name in ('plan.md', 'pr.md'):
        text = (tmp_path / 'plans' / T / name).read_text()
        assert '## Scripts (kept as they are)' in text
        assert row in text
        assert '| `scripts/run.sh` | none found |' in text
    # Scripts are not renamed, written or removed
    assert not any(w['path'].startswith('scripts/') for w in doc['content']['writes'])
    # Under smaller limits, pr.md loses the content rows, then the script rows (plan.md has
    # them all). One script row is never shown here: with the line that counts the other
    # file, the body is longer than with both rows.
    counts, limit = [], PR_LIMIT
    while True:
        try:
            body = pr_md(doc, limit=limit)
        except ValueError:
            break
        content, scripts = body.split('## Scripts (kept as they are)')
        scripts = scripts.split('\n## ')[0]
        counts.append((content.split('## Content')[1].count('\n| `'), scripts.count('\n| `')))
        limit = len(body) - 1
    assert counts == [(2, 2), (1, 2), (0, 2), (0, 0)]
    assert '\n... and 2 more files (plan.md lists them all).\n' in scripts
    # The files that contain old names are the last to go
    short = report._scripts(doc, shown=1)
    assert row in short
    assert 'run.sh' not in short
    assert '\n... and 1 more file (plan.md lists them all).\n' in short


def test_plan_all_or_nothing(repo, tmp_path, monkeypatch):
    """A plan that fails while its documents are built writes none of them."""

    def too_long(doc, limit=PR_LIMIT):
        raise ValueError(f'{doc["template"]}: the pull request body exceeds {limit} characters.')

    monkeypatch.setattr(report, 'pr_md', too_long)
    result = _plan(repo, tmp_path / 'plans')
    assert result.exit_code == 70  # an internal error
    assert 'internal error: ValueError' in result.output
    assert not (tmp_path / 'plans' / T).exists()


def test_plan_deterministic(repo, plan, tmp_path):
    assert _plan(repo, tmp_path / 'again').exit_code == 0
    for name in ('plan.json', 'plan.md', 'pr.md', 'renames.tsv'):
        assert (tmp_path / 'again' / T / name).read_bytes() == (plan.parent / name).read_bytes()


def test_plan_exit_codes(repo, git, tmp_path):
    out = tmp_path / 'plans'
    result = CliRunner().invoke(cli, ['migrate', 'plan', '--source', str(repo), '-o', str(out)])
    assert result.exit_code == 2  # neither -t nor --all
    assert _plan(repo, out, '--date', 'January').exit_code == 2
    result = CliRunner().invoke(
        cli, ['migrate', 'plan', '-t', 'tpl-Other', '--source', str(repo.parent), '-o', str(out)]
    )
    assert result.exit_code == 2
    assert 'tpl-Other' in result.output
    # A name no rule covers blocks the plan
    _link(repo, f'{T}_hemi-L_den-32k_odd.surf.gii', _key('x.surf.gii', b'odd'))
    _commit_all(repo, git, 'Odd')
    result = _plan(repo, out)
    assert result.exit_code == 1
    assert 'blocked' in result.output
    assert '## Needs a decision' in (out / T / 'plan.md').read_text()


def test_plan_legacy_skeleton(repo, tmp_path):
    """M301: a name of the legacy skeleton that the result would drop blocks the plan."""
    legacy = tmp_path / 'skel.zip'
    with zipfile.ZipFile(legacy, 'w') as archive:
        for path in [*TEXT, *ANNEXED, f'{T}_res-1_T1w.nii.gz']:
            if not path.startswith('.'):
                archive.writestr(f'{T}/{path}', b'')
    result = _plan(repo, tmp_path / 'plans', '--legacy-skeleton', str(legacy))
    assert result.exit_code == 1
    doc, _ = load_plan(tmp_path / 'plans' / T / 'plan.json')
    assert [(f['code'], f['path']) for f in doc['findings'] if f['blocking']] == [
        ('M301', f'{T}_res-1_T1w.nii.gz')
    ]
    assert doc['inputs']['legacy_skeleton']['name'] == 'skel.zip'


def test_apply(repo, plan, git):
    master = git(repo, 'rev-parse', 'master').strip()
    links = {path: os.readlink(repo / path) for path in ANNEXED}
    result = CliRunner().invoke(cli, ['migrate', 'apply', str(plan), str(repo)])
    assert result.exit_code == 0, result.output
    assert 'git push origin migrate/2.0.0' in result.output
    doc, digest = load_plan(plan)
    assert git(repo, 'symbolic-ref', '--short', 'HEAD').strip() == BRANCH
    assert git(repo, 'rev-parse', 'master').strip() == master
    log = git(repo, 'log', '--format=%s', f'master..{BRANCH}').splitlines()
    assert log == [
        'migrate(2.0): metadata of TemplateFlow 2.0 (2/2)',
        'migrate(2.0): file names of TemplateFlow 2.0 (1/2)',
    ]
    trailers = git(
        repo, 'log', '--format=%(trailers:key=Migration-Plan,valueonly)', f'master..{BRANCH}'
    ).split()
    assert trailers == [f'sha256:{digest}'] * 2

    # Commit 1: the same links under their new names, the copy merged, every row a rename
    first = f'{BRANCH}~1'
    new_mid = f'{T}_hemi-L_den-32k_midthickness.surf.gii'
    new_sidecar = f'{T}_hemi-L_den-32k_midthickness.json'
    assert git(repo, 'cat-file', '-p', f'{first}:{new_mid}') == links[MID]
    assert git(repo, 'cat-file', '-p', f'{first}:{new_sidecar}') == TEXT[SIDECAR]
    assert SPHERE not in git(repo, 'ls-tree', '--name-only', first).split()
    assert git(repo, 'show', f'{first}:.renames.tsv').splitlines() == [
        'old_path\tnew_path',
        f'{SIDECAR}\t{new_sidecar}',
        f'{MID}\t{new_mid}',
        f'{SPHERE}\t{T}_hemi-L_den-32k_sphere.surf.gii',
    ]
    # Commit 2: the sidecar's text and its n/a row; files written are in git
    assert f'{SIDECAR}\tn/a' in (repo / '.renames.tsv').read_text().splitlines()
    for item in doc['content']['writes'] + doc['content']['hidden']:
        mode, _, sha = git(repo, 'ls-tree', 'HEAD', '--', item['path']).split()[:3]
        assert (mode, sha) == ('100644', item['sha'])
        assert (repo / item['path']).read_text() == item['text']
    assert 'hemi-L_den-32k_sphere' in (repo / new_sidecar).read_text()
    assert (repo / '.github' / 'workflows' / 'ci.yml').exists()
    # The checkout is the plan's result
    assert load_checkout(repo).fingerprint() == doc['content']['fingerprint']
    assert git(repo, 'status', '--porcelain') == ''
    result = CliRunner().invoke(cli, ['migrate', 'verify', str(plan), str(repo)])
    assert result.exit_code == 0, result.output
    assert "master is not the plan's result" in verify_plan(doc, repo, 'master')[0]


def test_dry_run(repo, plan):
    before = _files(repo)
    result = CliRunner().invoke(cli, ['migrate', 'apply', '--dry-run', str(plan), str(repo)])
    assert result.exit_code == 0, result.output
    assert 'Dry run' in result.output
    assert _files(repo) == before


@pytest.mark.parametrize(
    ('change', 'message'),
    [
        ('dirty', 'The worktree has changes'),
        ('branch', 'exists already'),
        ('stale', 'README.md: changed'),
        ('adjusted', 'git-annex'),
        ('in the way', 'Untracked files are in the way'),
    ],
)
def test_refused(repo, plan, git, change, message):
    if change == 'dirty':
        (repo / 'CHANGES').write_text('Changed.\n')
    elif change == 'branch':
        git(repo, 'branch', BRANCH)
    elif change == 'stale':
        (repo / 'README.md').write_text(README + 'Changed.\n')
        _commit_all(repo, git, 'Later')
    elif change == 'adjusted':
        git(repo, 'switch', '-q', '-c', 'adjusted/master(unlocked)')
    else:
        (repo / f'{T}_hemi-L_den-32k_midthickness.json').write_text('{}\n')
    state = _state(repo, git)
    result = CliRunner().invoke(cli, ['migrate', 'apply', str(plan), str(repo)])
    assert result.exit_code == 1
    assert message in result.output
    assert _state(repo, git) == state


def test_refused_plan(repo, plan, git):
    doc, digest = load_plan(plan)
    state = _state(repo, git)
    with pytest.raises(ApplyError, match='blocked'):
        apply_plan({**doc, 'status': 'blocked'}, repo, plan_sha=digest)
    doc['content']['writes'][0]['text'] += 'Changed.\n'
    with pytest.raises(ApplyError, match="not the plan's"):
        apply_plan(doc, repo, plan_sha=digest)
    assert _state(repo, git) == state
    (plan.parent / 'other.json').write_text('{}')
    with pytest.raises(ApplyError, match='not a migration plan'):
        load_plan(plan.parent / 'other.json')


def test_refused_unlocked(repo, git, tmp_path):
    """An unlocked annexed file (a pointer in git) would be renamed as a text file."""
    (repo / MID).unlink()
    (repo / MID).write_text(f'/annex/objects/{_key(MID, ANNEXED[MID])}\n')
    _commit_all(repo, git, 'Unlocked')
    assert _plan(repo, tmp_path / 'plans').exit_code == 0
    doc, digest = load_plan(tmp_path / 'plans' / T / 'plan.json')
    with pytest.raises(ApplyError, match='unlocked annexed files'):
        apply_plan(doc, repo, plan_sha=digest)


@pytest.mark.parametrize('fault', ['before', 'after', 'dirty'])
def test_rollback(repo, plan, git, monkeypatch, fault):
    """A failure once the branch exists: HEAD, refs and worktree go back as they were."""
    switch = applying._switch

    def failing(root, target):
        if fault != 'before':
            switch(root, target)
        if fault == 'dirty':
            (root / 'CHANGES').write_text('Changed.\n')
            return
        raise CommandError('injected')

    monkeypatch.setattr(applying, '_switch', failing)
    state = _state(repo, git)
    doc, digest = load_plan(plan)
    with pytest.raises(ApplyError, match='rolled back to master'):
        apply_plan(doc, repo, plan_sha=digest)
    assert _state(repo, git) == state


def test_verify(repo, plan, git):
    doc, digest = load_plan(plan)
    apply_plan(doc, repo, plan_sha=digest)
    assert verify_plan(doc, repo) == []
    (repo / 'README.md').write_text(README + 'Changed.\n')
    _commit_all(repo, git, 'Edit')
    assert 'README.md: changed' in verify_plan(doc, repo)[0]
    result = CliRunner().invoke(cli, ['migrate', 'verify', str(plan), str(repo)])
    assert result.exit_code == 1


def test_apply_again(repo, git, tmp_path):
    """Planned again once its README is written, a migrated template gets one commit."""
    git(repo, 'rm', '-q', 'README.md')
    git(repo, 'commit', '-q', '-m', 'No README')
    assert _plan(repo, tmp_path / 'first').exit_code == 0
    first, digest = load_plan(tmp_path / 'first' / T / 'plan.json')
    assert not first['flip']
    apply_plan(first, repo, plan_sha=digest)
    migrated = git(repo, 'rev-parse', 'HEAD').strip()

    authored = tmp_path / 'authored' / T
    authored.mkdir(parents=True)
    (authored / 'README.md').write_text(README)
    out = tmp_path / 'second'
    assert _plan(repo, out, '--authored', str(authored.parent)).exit_code == 0
    plan = out / T / 'plan.json'
    second, digest = load_plan(plan)
    assert second['flip']
    assert (second['names']['renames'], second['names']['rows']) == ([], first['content']['rows'])
    result = CliRunner().invoke(
        cli, ['migrate', 'apply', '--branch', 'readme', str(plan), str(repo)]
    )
    assert result.exit_code == 0, result.output
    assert "fingerprint of the metadata commit is the plan's" in result.output
    assert 'file names:' not in result.output
    assert git(repo, 'log', '--format=%s', f'{migrated}..readme').splitlines() == [
        'migrate(2.0): metadata of TemplateFlow 2.0'
    ]
    assert (repo / 'README.md').read_text() == README
    assert verify_plan(second, repo) == []

    # Planned once more, nothing is left to do
    assert _plan(repo, tmp_path / 'third', '--authored', str(authored.parent)).exit_code == 0
    third, digest = load_plan(tmp_path / 'third' / T / 'plan.json')
    state = _state(repo, git)
    with pytest.raises(ApplyError, match='changes nothing'):
        apply_plan(third, repo, plan_sha=digest, branch='again')
    assert _state(repo, git) == state


def test_archive_template(skeleton_v2, tmp_path, git):
    """A template of the Archive: planned from its checkout as from the zip, then applied."""
    name = 'tpl-MNI152NLin2009cSym'
    root = tmp_path / name
    root.mkdir()
    git(root, 'init', '-q', '-b', 'master')
    for path, entry in load_v2_zip(skeleton_v2)[name].entries.items():
        if entry.content is None:
            ext = ''.join(PurePosixPath(path).suffixes[-2:])
            _link(root, path, f'MD5E-s{entry.size}--{entry.md5}{ext}')
        else:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(entry.content)
    _commit_all(root, git, 'Template')
    out = tmp_path / 'plans'
    for source, folder in ((skeleton_v2, 'zip'), (root, 'checkout')):
        result = CliRunner().invoke(
            cli,
            ['migrate', 'plan', '-t', name, '--source', str(source)]
            + ['-o', str(out / folder), '--date', DATE],
        )
        assert result.exit_code == 0, result.output
    zipped, from_checkout = (
        json.loads((out / folder / name / 'plan.json').read_text())
        for folder in ('zip', 'checkout')
    )
    for part in ('names', 'content', 'rows', 'findings', 'validation'):
        assert zipped[part] == from_checkout[part], part
    assert zipped['base']['fingerprint'] == from_checkout['base']['fingerprint']
    result = CliRunner().invoke(
        cli, ['migrate', 'apply', str(out / 'zip' / name / 'plan.json'), str(root)]
    )
    assert result.exit_code == 0, result.output
    assert load_checkout(root).fingerprint() == zipped['content']['fingerprint']


@pytest.mark.annex
def test_git_annex(tmp_path, git):
    """With git-annex: keys follow the renames, fsck passes, and text files stay in git."""
    if shutil.which('git-annex') is None:
        pytest.skip('git-annex is not installed')
    root = tmp_path / T
    root.mkdir()
    git(root, 'init', '-q', '-b', 'master')
    git(root, 'annex', 'init', '-q', 'tests')
    for path, text in TEXT.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    for path, data in ANNEXED.items():
        (root / path).write_bytes(data)
    git(root, 'annex', 'add', '-q', '--force-large', *ANNEXED)
    git(root, 'add', *TEXT)
    git(root, 'commit', '-q', '-m', 'Template')
    keys = {path: git(root, 'annex', 'lookupkey', path).strip() for path in ANNEXED}

    assert _plan(root, tmp_path / 'plans').exit_code == 0
    plan = tmp_path / 'plans' / T / 'plan.json'
    result = CliRunner().invoke(cli, ['migrate', 'apply', str(plan), str(root)])
    assert result.exit_code == 0, result.output
    doc, _ = load_plan(plan)
    for item in doc['names']['renames']:
        if item['old'] in keys:
            assert git(root, 'annex', 'lookupkey', item['new']).strip() == keys[item['old']]
            assert (root / item['new']).read_bytes() == ANNEXED[item['old']]
    git(root, 'annex', 'fsck', '--fast', '-q')
    for item in doc['content']['writes'] + doc['content']['hidden']:
        assert git(root, 'cat-file', '-p', f'HEAD:{item["path"]}') == item['text']
    assert git(root, 'status', '--porcelain') == ''
