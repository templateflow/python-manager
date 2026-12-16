"""Contributions: the changes of a pull request on a template, and their checks (TF9xx)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path, PurePosixPath

import pytest
from click.testing import CliRunner

from tfmanager import contribution
from tfmanager.annex import Presence, gin_object_url
from tfmanager.cli import cli
from tfmanager.contribution import (
    ContributionError,
    check,
    diff,
    report,
    template_name,
    validate_ref,
)
from tfmanager.tests.conftest import LABEL, template_files, write_branch

T = f'tpl-{LABEL}'
OWN = f'https://gin.g-node.org/templateflow/{T}'
SOURCE = f'https://gin.g-node.org/someone/{T}'
SULC = f'{T}_hemi-L_den-32k_sulc.shape.gii'
CURV = f'{T}_hemi-L_den-32k_curv.shape.gii'
T2W = f'{T}_res-1_T2w.nii.gz'


def key_of(path: str, data: bytes, backend: str = 'MD5E') -> str:
    ext = ''.join(PurePosixPath(path).suffixes[-2:])
    algo = backend.removesuffix('E').lower()
    return f'{backend}-s{len(data)}--{hashlib.new(algo, data).hexdigest()}{ext}'


def annex(root: Path, path: str, data: bytes | None = None, backend: str = 'MD5E') -> str:
    """An annexed file, as a link to its key (content absent)."""
    key = key_of(path, path.encode() if data is None else data, backend)
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.exists():
        target.unlink()
    os.symlink('../' * path.count('/') + f'.git/annex/objects/Xx/Yy/{key}/{key}', target)
    return key


def write(root: Path, path: str, content: str | bytes) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        target.unlink()
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content)


def commit(root: Path, git, message: str = 'change') -> str:
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '--allow-empty', '-m', message)
    return git(root, 'rev-parse', 'HEAD').strip()


@pytest.fixture
def repo(tmp_path, git):
    """A template repository at its base (``master``), with ``pr`` checked out."""
    root = tmp_path / T
    root.mkdir()
    git(root, 'init', '-q', '-b', 'master')
    for path, content in template_files().items():
        if content is None:
            annex(root, path)
        else:
            write(root, path, content)
    commit(root, git, 'base')
    git(root, 'switch', '-q', '-c', 'pr')
    return root


def entry(root: Path, line: str = 'Fixed things.') -> None:
    """A new CHANGES entry."""
    write(root, 'CHANGES', f'2.0.1: {line}\n' + (root / 'CHANGES').read_text())


def codes(result, prefix: str = 'TF9') -> list[tuple[str, str | None]]:
    return sorted((i.code, i.path) for i in result.issues if i.code.startswith(prefix))


def test_diff_lists_the_changes(repo, git):
    annex(repo, T2W)
    write(repo, 'README.md', (repo / 'README.md').read_text() + '\nMore.\n')
    (repo / f'{T}_res-2_T1w.nii.gz').unlink()
    git(repo, 'mv', SULC, CURV)
    write(repo, '.renames.tsv', f'old_path\tnew_path\n{SULC}\t{CURV}\n{T}_res-2_T1w.nii.gz\tn/a\n')
    entry(repo)
    head = commit(repo, git)
    # The base moved on since: its new file is not a change of the contribution
    git(repo, 'switch', '-q', 'master')
    write(repo, 'docs/other.md', '# Other\n')
    commit(repo, git, 'elsewhere')

    changes = diff(repo, 'master', 'pr')
    assert changes.added == ['.renames.tsv', T2W]
    assert changes.modified == ['CHANGES', 'README.md']
    assert changes.deleted == [f'{T}_res-2_T1w.nii.gz']
    assert changes.renamed == [(SULC, CURV)]
    assert changes.head.treeish == head
    assert changes.base.treeish == git(repo, 'rev-parse', 'master~1').strip()

    result = check(changes)
    assert codes(result) == []
    assert [(a.path, a.size) for a in result.annexed] == [(T2W, len(T2W))]
    assert result.generated == []


def test_unrecorded_removals(repo, git):
    """TF901: every removed path needs a row of .renames.tsv, and the table must hold."""
    (repo / f'{T}_res-2_T1w.nii.gz').unlink()
    git(repo, 'mv', SULC, CURV)
    entry(repo)
    commit(repo, git)
    result = check(diff(repo, 'master', 'pr'))
    found = {i.path: i for i in result.issues if i.code == 'TF901'}
    assert found[SULC].message == f'Renamed to {CURV}, and .renames.tsv has no row for it.'
    assert found[SULC].suggestion == f'{SULC}\t{CURV}'
    assert found[f'{T}_res-2_T1w.nii.gz'].suggestion == f'{T}_res-2_T1w.nii.gz\tn/a'
    assert found[SULC].severity == 'error'

    write(
        repo,
        '.renames.tsv',
        f'old_path\tnew_path\n{SULC}\tgone.nii.gz\n{T}_res-2_T1w.nii.gz\tpurge\n',
    )
    commit(repo, git)
    result = check(diff(repo, 'master', 'pr'))
    assert codes(result) == [('TF901', '.renames.tsv')]
    assert "Line 2: 'gone.nii.gz' is not a file of the template." in str(result.issues)


def test_storage(repo, git):
    """TF902: binary files go to the annex; TF903: annex keys are MD5E."""
    write(repo, T2W, b'\x1f\x8b\x08\x00\x00\x00\x00\x00binary')
    write(repo, f'{T}_hemi-R_den-32k_sulc.shape.gii', '<?xml version="1.0"?><GIFTI/>\n')
    write(repo, f'{T}_from-Other_mode-image_xfm.txt', '#Insight Transform File V1.0\n')
    sha = annex(repo, f'{T}_res-2_T2w.nii.gz', b'T2w', backend='SHA256E')
    entry(repo)
    commit(repo, git)
    result = check(diff(repo, 'master', 'pr'))
    assert codes(result) == [
        ('TF902', f'{T}_hemi-R_den-32k_sulc.shape.gii'),
        ('TF902', T2W),
        ('TF903', f'{T}_res-2_T2w.nii.gz'),
    ]
    assert f'Annexed with the key {sha}.' in str(result.issues)


def test_maintained_files_and_changes(repo, git):
    """TF904: .github/, .datalad/ and .gitattributes; TF905: a new CHANGES entry."""
    write(repo, '.gitattributes', '* annex.backend=SHA256E\n')
    write(repo, '.github/workflows/x.yml', 'on: push\n')
    (repo / '.datalad' / 'config').unlink()
    commit(repo, git)
    result = check(diff(repo, 'master', 'pr'))
    assert codes(result) == [
        ('TF904', '.datalad/config'),
        ('TF904', '.gitattributes'),
        ('TF904', '.github/workflows/x.yml'),
    ]
    assert 'Deleted.' in str(result.issues)
    # A maintainer's branch of the template's own repository may change them
    result = check(diff(repo, 'master', 'pr'), same_repo=True)
    assert codes(result) == []
    assert result.skipped == ['TF904', 'TF906']

    write(repo, 'README.md', (repo / 'README.md').read_text() + '\nMore.\n')
    commit(repo, git)
    result = check(diff(repo, 'master', 'pr'))
    tf905 = [i for i in result.issues if i.code == 'TF905']
    assert [(i.path, i.severity, i.message) for i in tf905] == [
        ('CHANGES', 'warning', 'No new entry.')
    ]
    entry(repo)
    commit(repo, git)
    assert 'TF905' not in {i.code for i in check(diff(repo, 'master', 'pr')).issues}


@pytest.fixture(autouse=True)
def sleeps(monkeypatch):
    """The pauses before retries of TF906, recorded instead of waited."""
    waited = []
    monkeypatch.setattr(contribution.time, 'sleep', waited.append)
    return waited


class FakeGin:
    """Answers ``reach(url, key)`` from the repositories that hold each key."""

    def __init__(self, holds: dict[str, set[str]]):
        self.holds = holds
        self.asked = []

    def __call__(self, url, key):
        self.asked.append(url)
        repo = url.split('/annex/objects/')[0]
        if key in self.holds.get(repo, ()):
            return Presence(url, True, size=1)
        return Presence(url, False, 'HTTP 500 from gin.g-node.org')


# The fork's git-annex branch: TemplateFlow's GIN is gin-src, the contributor's is
# gin-<login> (sources count by location, whatever their name)
REMOTE_LOG = (
    f'f333 autoenable=true location={SOURCE} name=gin-someone type=git timestamp=1711458903s\n'
    f'f334 autoenable=true location={OWN} name=gin-src type=git timestamp=1711458903s\n'
)


def test_reachability(repo, git, sleeps):
    """TF906: new content is on TemplateFlow's GIN, or on a GIN the head records."""
    key = annex(repo, T2W, b'T2w')
    entry(repo)
    commit(repo, git)
    changes = diff(repo, 'master', 'pr')

    # No network: nothing is asked, and nothing is known
    result = check(changes)
    assert codes(result) == []
    assert (result.annexed[0].on_templateflow_gin, result.annexed[0].on_source) == (None, None)

    # Without a git-annex branch, only TemplateFlow's GIN is asked (its 500, again twice)
    gin = FakeGin({})
    result = check(changes, reach=gin)
    assert gin.asked == [gin_object_url(OWN, key)] * 3
    assert codes(result) == [('TF906', T2W)]
    assert 'the git-annex branch records no GIN repository' in result.issues[-1].message
    assert result.issues[-1].severity == 'error'

    write_branch(repo, {'remote.log': REMOTE_LOG})
    result = check(changes, reach=FakeGin({SOURCE: {key}}))
    assert codes(result) == []
    assert (result.annexed[0].on_templateflow_gin, result.annexed[0].on_source) == (False, SOURCE)

    result = check(changes, reach=FakeGin({OWN: {key}}))
    assert (result.annexed[0].on_templateflow_gin, result.annexed[0].on_source) == (True, None)

    result = check(changes, reach=FakeGin({}))
    message = next(i.message for i in result.issues if i.code == 'TF906')
    assert message == (
        f'Not served: gin.g-node.org/templateflow/{T}: HTTP 500 from gin.g-node.org; '
        f'gin.g-node.org/someone/{T}: HTTP 500 from gin.g-node.org.'
    )

    # A source under any name; TemplateFlow's GIN under any name or spelling is not one
    other = f'https://gin.g-node.org/other/{T}'
    write_branch(
        repo,
        {
            'remote.log': (
                f'a1 location={other}.git name=mirror type=git timestamp=1s\n'
                f'a2 location={OWN.replace("templateflow", "TemplateFlow")}/ name=x type=git '
                'timestamp=1s\n'
            )
        },
    )
    gin = FakeGin({other: {key}})
    sleeps.clear()
    result = check(changes, reach=gin)
    assert result.annexed[0].on_source == other
    assert gin.asked == [gin_object_url(OWN, key), gin_object_url(other, key)]
    assert sleeps == []  # served: TemplateFlow's 500 is not asked again

    # The fork's git-annex branch, fetched under another name
    write_branch(repo, {'remote.log': ''})
    write_branch(repo, {'remote.log': REMOTE_LOG}, ref='refs/remotes/fork/git-annex')
    result = check(
        changes, annex_ref='refs/remotes/fork/git-annex', reach=FakeGin({SOURCE: {key}})
    )
    assert result.annexed[0].on_source == SOURCE


class Script:
    """Answers ``reach(url, key)`` with the next reason scripted for its repository
    (``''``: served), the last one forever."""

    def __init__(self, **answers: list[str]):
        self.answers = {OWN if name == 'own' else SOURCE: list(a) for name, a in answers.items()}
        self.asked = []

    def __call__(self, url, key):
        repo = url.split('/annex/objects/')[0]
        self.asked.append('own' if repo == OWN else 'source')
        script = self.answers[repo]
        reason = script.pop(0) if len(script) > 1 else script[0]
        return Presence(url, not reason, reason)


E500 = 'HTTP 500 from gin.g-node.org'
E404 = 'HTTP 404 from gin.g-node.org'
DOWN = 'gin.g-node.org: [Errno 111] Connection refused'


@pytest.mark.parametrize(
    ('script', 'asked', 'waited', 'found'),
    [
        # A hiccup of TemplateFlow's GIN: asked again after 1 s, then 3 s
        (Script(own=[E500, E500, ''], source=[E404]), 'own source own own', [1, 3], (True, None)),
        # The source serves it: TemplateFlow's 500 (a key GIN lacks) is not asked again
        (Script(own=[E500], source=['']), 'own source', [], (False, SOURCE)),
        # Only failures worth another try are asked again
        (Script(own=[E404], source=[DOWN, '']), 'own source source', [1], (False, SOURCE)),
        (Script(own=[E404], source=[E404]), 'own source', [], None),
        (Script(own=[DOWN], source=[DOWN]), 'own source own source own source', [1, 3], None),
    ],
)
def test_reach_retries(repo, git, sleeps, script, asked, waited, found):
    """TF906 asks again, twice, the repositories that failed on the server or network."""
    annex(repo, T2W, b'T2w')
    entry(repo)
    commit(repo, git)
    write_branch(repo, {'remote.log': REMOTE_LOG})
    result = check(diff(repo, 'master', 'pr'), reach=script)
    assert ' '.join(script.asked) == asked
    assert sleeps == waited
    item = result.annexed[0]
    if found is None:
        assert codes(result) == [('TF906', T2W)]
        assert script.answers[SOURCE][-1] in result.issues[-1].message
    else:
        assert codes(result) == []
        assert (item.on_templateflow_gin, item.on_source) == found


def test_renamed_content_is_not_new(repo, git):
    git(repo, 'mv', SULC, CURV)
    write(repo, '.renames.tsv', f'old_path\tnew_path\n{SULC}\t{CURV}\n')
    entry(repo)
    commit(repo, git)
    gin = FakeGin({})
    result = check(diff(repo, 'master', 'pr'), reach=gin)
    assert result.annexed == []
    assert gin.asked == []
    assert codes(result) == []


def test_report(repo, git, monkeypatch):
    monkeypatch.delenv('GITHUB_REPOSITORY', raising=False)
    annex(repo, T2W, b'T2w')
    git(repo, 'mv', SULC, CURV)
    write(repo, '.renames.tsv', f'old_path\tnew_path\n{SULC}\t{CURV}\n')
    entry(repo)
    head = commit(repo, git)
    doc = report(check(diff(repo, 'master', 'pr')))
    assert json.loads(json.dumps(doc)) == doc
    assert doc['schema'] == 1
    assert (doc['repo'], doc['template']) == (T, T)
    assert doc['head'] == {'ref': 'pr', 'sha': head}
    assert doc['base']['ref'] == 'master'
    assert doc['files'] == {
        'added': ['.renames.tsv', T2W],
        'modified': ['CHANGES'],
        'deleted': [],
        'renamed': [{'from': SULC, 'to': CURV}],
    }
    assert doc['annexed'] == [
        {
            'path': T2W,
            'key': key_of(T2W, b'T2w'),
            'size': 3,
            'on_templateflow_gin': None,
            'on_source': None,
        }
    ]
    assert doc['renames'] == [{'old_path': SULC, 'new_path': CURV}]
    assert set(doc['validation']) == {'ruleset', 'mode', 'level', 'summary', 'issues', 'skipped'}
    assert doc['validation']['skipped'] == ['TF906']
    assert doc['validation']['mode'] == 'strict'
    assert doc['generated_up_to_date'] is True
    monkeypatch.setenv('GITHUB_REPOSITORY', f'templateflow/{T}')
    assert report(check(diff(repo, 'master', 'pr')))['repo'] == f'templateflow/{T}'


def test_generated_files_out_of_date(repo, git):
    atlases = repo / f'{T}_atlases.tsv'
    write(repo, atlases.name, atlases.read_text().replace('The Smith atlas', 'Smith'))
    entry(repo)
    commit(repo, git)
    result = check(diff(repo, 'master', 'pr'))
    assert [(c.path, c.action) for c in result.generated] == [
        ('atlas-Smith2020_description.json', 'update')
    ]
    assert report(result)['generated_up_to_date'] is False
    assert 'TF607' in {i.code for i in result.issues}


def test_clone_under_another_name(repo, git, tmp_path):
    work = tmp_path / 'work'
    git(tmp_path, 'clone', '-q', '--no-local', '-b', 'pr', str(repo), str(work))
    assert template_name(work, 'HEAD') == T
    issues, meta = validate_ref(work, 'HEAD')
    assert not [i for i in issues if i.severity == 'error']
    assert meta['mode'] == 'strict'
    write(work, 'template_description.json', '{"Identifier": "../x"}')
    commit(work, git)
    with pytest.raises(ContributionError, match='clone it as tpl-<label>'):
        template_name(work, 'HEAD')
    with pytest.raises(ContributionError, match='no such commit'):
        diff(work, 'nope', 'HEAD')
    with pytest.raises(ContributionError, match='Not a git reference'):
        diff(work, '--all', 'HEAD')


def run(*args):
    return CliRunner().invoke(cli, [str(a) for a in args])


def test_cli_contribution_json(repo, git, tmp_path):
    annex(repo, T2W, b'T2w')
    (repo / f'{T}_res-2_T1w.nii.gz').unlink()
    commit(repo, git)
    out = tmp_path / 'contribution.json'
    result = run(
        'validate', '--repo', repo, '--ref', 'pr', '--base', 'master', '--offline',
        '--format', 'json', '-o', out,
    )  # fmt: skip
    assert result.exit_code == 1, result.output
    doc = json.loads(out.read_text())
    assert doc['schema'] == 1
    assert doc['files']['deleted'] == [f'{T}_res-2_T1w.nii.gz']
    found = {(i['code'], i['severity']) for i in doc['validation']['issues']}
    assert {('TF901', 'error'), ('TF905', 'warning')} <= found

    result = run('validate', '--repo', repo, '--ref', 'pr', '--base', 'master', '--offline')
    assert result.exit_code == 1
    assert 'TF901 unrecorded-removal' in result.output


def test_cli_same_repo(repo, git, tmp_path):
    write(repo, '.github/workflows/x.yml', 'on: push\n')
    commit(repo, git)
    args = ['validate', '--repo', repo, '--ref', 'pr', '--base', 'master', '--offline']
    result = run(*args, '--format', 'json')
    assert result.exit_code == 1
    assert 'TF904' in {i['code'] for i in json.loads(result.output)['validation']['issues']}
    result = run(*args, '--same-repo', '--format', 'json')
    assert result.exit_code == 0, result.output
    doc = json.loads(result.output)
    assert doc['validation']['skipped'] == ['TF904', 'TF906']
    assert 'TF904' not in {i['code'] for i in doc['validation']['issues']}


def test_cli_ref_without_base(repo, git):
    """--ref alone validates a commit; the JSON is that of `tfmgr validate`."""
    write(repo, 'LICENSE', 'not a license\n')
    commit(repo, git)
    result = run('validate', '--repo', repo, '--ref', 'pr', '--format', 'json')
    doc = json.loads(result.output)
    assert set(doc) == {'ruleset', 'bids', 'mode', 'level', 'summary', 'issues'}
    assert 'TF504' not in {i['code'] for i in doc['issues']}
    assert run('validate', '--repo', repo, '--ref', 'master').exit_code == 0


@pytest.mark.parametrize(
    'args',
    [
        ['validate', '--base', 'master'],
        ['validate', '--ref', 'pr', '.'],
        ['validate', '--ref', 'pr', '--archive'],
        ['validate', '--ref', 'nope'],
        ['validate', '--ref', 'pr', '--base', 'nope'],
        ['generate', 'all', '--ref', 'pr'],
        ['generate', 'templates', '--check', '--ref', 'pr'],
    ],
)
def test_cli_usage_errors(repo, args, monkeypatch):
    monkeypatch.chdir(repo)
    if args[0] == 'validate' and '--repo' not in args:
        args = [*args, '--repo', str(repo)]
    result = run(*args)
    assert result.exit_code == 2, result.output


def test_cli_generate_check_ref(repo, git):
    assert run('generate', 'all', '--check', '--ref', 'pr', repo).output == 'Up to date.\n'
    atlases = repo / f'{T}_atlases.tsv'
    write(repo, atlases.name, atlases.read_text().replace('The Smith atlas', 'Smith'))
    commit(repo, git)
    result = run('generate', 'atlases', '--check', '--ref', 'pr', repo)
    assert result.exit_code == 1
    assert result.output == 'would update atlas-Smith2020_description.json\n'
    # The checkout is not read: master is still up to date
    assert run('generate', 'all', '--check', '--ref', 'master', repo).exit_code == 0


@pytest.mark.annex
def test_real_git_annex(tmp_path, git):
    """Keys, renames and backends as git-annex writes them."""
    if shutil.which('git-annex') is None:
        pytest.skip('git-annex is not installed')
    root = tmp_path / T
    root.mkdir()
    git(root, 'init', '-q', '-b', 'master')
    git(root, 'annex', 'init', '-q', 'test')
    files = template_files()
    files['.gitattributes'] = (
        '* annex.backend=MD5E\n* annex.largefiles=nothing\n'
        '*.nii.gz annex.largefiles=anything\n*.gii annex.largefiles=anything\n'
        '*.h5 annex.largefiles=anything\n'
    )
    for path, content in files.items():
        write(root, path, content if content is not None else b'\0' + path.encode())
    git(root, 'annex', 'add', '-q', '.')
    commit(root, git, 'base')
    git(root, 'switch', '-q', '-c', 'pr')
    git(root, 'mv', SULC, CURV)
    write(root, '.renames.tsv', f'old_path\tnew_path\n{SULC}\t{CURV}\n')
    write(root, T2W, b'\0T2w')
    git(root, 'annex', 'add', '-q', '--backend=SHA256E', T2W)
    write(root, f'{T}_res-2_T2w.nii.gz', b'\0binary')
    git(root, 'annex', 'add', '-q', '--force-small', f'{T}_res-2_T2w.nii.gz')
    entry(root)
    commit(root, git)
    changes = diff(root, 'master', 'pr')
    assert changes.renamed == [(SULC, CURV)]
    assert changes.added == ['.renames.tsv', T2W, f'{T}_res-2_T2w.nii.gz']
    result = check(changes)
    assert codes(result) == [('TF902', f'{T}_res-2_T2w.nii.gz'), ('TF903', T2W)]
    assert [a.key.split('-')[0] for a in result.annexed] == ['SHA256E']
