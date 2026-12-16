"""``tfmgr doctor``, with its commands and GIN's API stubbed."""

from __future__ import annotations

import functools
import json
import subprocess

import pytest
from click.testing import CliRunner

from tfmanager import doctor as doc
from tfmanager import errors
from tfmanager.cli import cli

GH_STATUS = ('gh', 'auth', 'status', '--hostname', 'github.com', '--active')
SSH = ('ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', '-T', 'git@gin.g-node.org')


def gh_json(state='success', scopes='gist, read:org, repo, workflow', login='someone'):
    entry = {'state': state, 'active': True, 'host': 'github.com', 'login': login}
    entry['scopes'] = scopes
    return json.dumps({'hosts': {'github.com': [entry]}})


HEALTHY = {
    ('git', '--version'): (0, 'git version 2.51.0\n', ''),
    ('git', 'annex', 'version', '--raw'): (0, '10.20250416-gc6a8d4d', ''),
    ('git', 'config', '--get', 'user.name'): (0, 'Jane Doe\n', ''),
    ('git', 'config', '--get', 'user.email'): (0, 'jane@example.org\n', ''),
    ('gh', '--version'): (0, 'gh version 2.86.0 (2026-01-21)\n', ''),
    (*GH_STATUS, '--json', 'hosts'): (0, gh_json(), ''),
    SSH: (
        0,
        '',
        "Hi there, You've successfully authenticated, but GIN does not provide shell access.\n",
    ),
}


class Runner:
    def __init__(self):
        self.table = dict(HEALTHY)
        self.calls = []

    def __call__(self, cmd, env=None, timeout=None):
        self.calls.append(tuple(cmd))
        answer = self.table.get(tuple(cmd))
        if answer is None:
            raise AssertionError(f'unexpected command {cmd}')
        if isinstance(answer, BaseException):
            raise answer
        rc, out, err = answer
        return subprocess.CompletedProcess(cmd, rc, out, err)


def http(status=200, body=b'{"login": "jane", "username": "jane"}'):
    calls = []

    def get(url, headers, timeout=30):
        calls.append((url, headers))
        if isinstance(status, BaseException):
            raise status
        return status, body

    get.calls = calls
    return get


@pytest.fixture
def run(monkeypatch):
    for var in ('GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL'):
        monkeypatch.delenv(var, raising=False)
    return Runner()


def doctor(run, tmp_path, **kwargs):
    kwargs.setdefault('http_get', http())
    kwargs.setdefault('disk_usage', lambda path: (100 << 30, 50 << 30, 50 << 30))
    return doc.Doctor(workdir=tmp_path / 'work', run=run, **kwargs)


def by_check(findings):
    return {f.check: f for f in findings}


def test_healthy(run, tmp_path):
    findings = doctor(run, tmp_path, gin_token='secret').checks()
    assert [f.status for f in findings] == ['ok'] * 8
    found = by_check(findings)
    assert found['github'].details['login'] == 'someone'
    assert found['gin-token'].details['login'] == 'jane'
    assert found['disk'].details['path'] == str(tmp_path)  # the closest existing folder
    assert doc.exit_code(findings) == 0
    assert doc.render(findings).endswith('Ready: tfmgr add can go on.')


def test_gin_token_is_optional(run, tmp_path):
    get = http()
    found = by_check(doctor(run, tmp_path, http_get=get).checks())
    assert found['gin-token'].status == 'skipped'
    assert get.calls == []


def test_gin_token_is_sent_to_the_user_endpoint(run, tmp_path):
    get = http()
    doctor(run, tmp_path, http_get=get, gin_token='secret').checks()
    assert get.calls == [
        (
            'https://gin.g-node.org/api/v1/user',
            {'Authorization': 'token secret', 'Accept': 'application/json'},
        )
    ]


@pytest.mark.parametrize(
    ('status', 'code'),
    [(401, errors.ENVIRONMENT), (502, errors.REMOTE), (OSError('unreachable'), errors.REMOTE)],
)
def test_gin_token_refused_or_unreachable(run, tmp_path, status, code):
    findings = doctor(run, tmp_path, http_get=http(status, b''), gin_token='bad').checks()
    assert by_check(findings)['gin-token'].code == code
    assert doc.exit_code(findings) == code


def test_missing_tools(run, tmp_path):
    run.table[('gh', '--version')] = FileNotFoundError('gh')
    run.table[('git', 'annex', 'version', '--raw')] = (1, '', "git: 'annex' is not a git command")
    findings = doctor(run, tmp_path).checks()
    found = by_check(findings)
    assert found['gh'].status == 'error' and 'cli.github.com' in found['gh'].fix
    assert found['git-annex'].status == 'error'
    assert found['github'].status == 'skipped'
    assert doc.exit_code(findings) == errors.ENVIRONMENT
    assert not any(c[0] == 'gh' and c[1] == 'auth' for c in run.calls)


def test_old_git_annex(run, tmp_path):
    run.table[('git', 'annex', 'version', '--raw')] = (0, '10.20220504-g35cafb7', '')
    found = by_check(doctor(run, tmp_path).checks())
    assert found['git-annex'].status == 'error'
    assert 'too old (DataLad needs 10.' in found['git-annex'].message


def test_old_git(run, tmp_path):
    run.table[('git', '--version')] = (0, 'git version 2.25.1\n', '')
    found = by_check(doctor(run, tmp_path).checks())
    assert 'too old' in found['git'].message


def test_identity_from_the_environment(run, tmp_path, monkeypatch):
    run.table[('git', 'config', '--get', 'user.name')] = (1, '', '')
    run.table[('git', 'config', '--get', 'user.email')] = (1, '', '')
    found = by_check(doctor(run, tmp_path).checks())
    assert found['identity'].status == 'error'
    assert 'user.name' in found['identity'].fix and 'user.email' in found['identity'].fix
    monkeypatch.setenv('GIT_AUTHOR_NAME', 'Jane')
    monkeypatch.setenv('GIT_AUTHOR_EMAIL', 'jane@example.org')
    assert by_check(doctor(run, tmp_path).checks())['identity'].status == 'ok'


@pytest.mark.parametrize(
    ('answer', 'status', 'code', 'text'),
    [
        ((0, gh_json(scopes='gist, read:org, repo'), ''), 'warning', 0, 'workflow'),
        ((0, gh_json(scopes='public_repo, workflow'), ''), 'ok', 0, 'someone'),
        ((0, gh_json(scopes='read:org'), ''), 'error', errors.ENVIRONMENT, 'cannot create'),
        ((0, gh_json(scopes=''), ''), 'warning', 0, 'unknown'),
        ((0, gh_json(state='error'), ''), 'error', errors.ENVIRONMENT, 'not logged in'),
        ((0, gh_json(state='timeout'), ''), 'error', errors.REMOTE, 'did not answer'),
        ((0, json.dumps({'hosts': {}}), ''), 'error', errors.ENVIRONMENT, 'not logged in'),
    ],
)
def test_github(run, tmp_path, answer, status, code, text):
    run.table[(*GH_STATUS, '--json', 'hosts')] = answer
    finding = by_check(doctor(run, tmp_path).checks())['github']
    assert (finding.status, finding.code) == (status, code)
    assert text in finding.message


def test_github_without_json(run, tmp_path):
    """gh before --json: the text of gh auth status."""
    run.table[(*GH_STATUS, '--json', 'hosts')] = (1, '', 'unknown flag: --json')
    run.table[GH_STATUS[:-1]] = (
        0,
        '',
        'github.com\n  ✓ Logged in to github.com as someone (oauth_token)\n'
        "  ✓ Token scopes: 'gist', 'read:org', 'repo'\n",
    )
    finding = by_check(doctor(run, tmp_path).checks())['github']
    assert finding.status == 'warning'
    assert finding.details == {'login': 'someone', 'scopes': ['gist', 'read:org', 'repo']}
    run.table[GH_STATUS[:-1]] = (1, '', 'You are not logged into any GitHub hosts.')
    finding = by_check(doctor(run, tmp_path).checks())['github']
    assert finding.status == 'error' and 'gh auth login' in finding.fix


@pytest.mark.parametrize(
    ('answer', 'code', 'text'),
    [
        ((255, '', 'git@gin.g-node.org: Permission denied (publickey).'), 3, 'refused'),
        ((255, '', 'Host key verification failed.'), 3, 'host key'),
        ((255, '', 'ssh: connect to host gin.g-node.org port 22: Connection timed out'), 4, ''),
        ((255, '', 'ssh: Could not resolve hostname gin.g-node.org'), 4, ''),
        (subprocess.TimeoutExpired('ssh', 60), 4, 'did not answer'),
        (FileNotFoundError('ssh'), 3, 'ssh is not installed'),
    ],
)
def test_gin_ssh(run, tmp_path, answer, code, text):
    run.table[SSH] = answer
    findings = doctor(run, tmp_path).checks()
    finding = by_check(findings)['gin-ssh']
    assert (finding.status, finding.code) == ('error', code)
    assert text in finding.message
    assert doc.exit_code(findings) == code


@pytest.mark.parametrize('changed', [False, True])
def test_gin_host_key(run, tmp_path, changed):
    """tfmgr doctor accepts no host key: it says how to check GIN's, and trust it."""
    error = 'No ED25519 host key is known for gin.g-node.org.\nHost key verification failed.'
    if changed:
        error = f'@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@\n{error}'
    run.table[SSH] = (255, '', error)
    finding = by_check(doctor(run, tmp_path).checks())['gin-ssh']
    assert (finding.status, finding.code) == ('error', errors.ENVIRONMENT)
    assert finding.fix.endswith(doc.TRUST_GIN)
    assert '-o HostKeyAlgorithms=ecdsa-sha2-nistp256 -T git@gin.g-node.org' in finding.fix
    assert doc.GIN_CLIENT_CONFIG in finding.fix and 'ssh-keygen -lf' in finding.fix
    assert ('ssh-keygen -R gin.g-node.org' in finding.fix) is changed
    assert 'accept-new' not in ' '.join(next(c for c in run.calls if c[0] == 'ssh'))


def test_worst_finding_wins(run, tmp_path):
    """A problem of the environment comes before one of a remote service."""
    unreachable = 'ssh: connect to host gin.g-node.org port 22: Network is unreachable'
    run.table[SSH] = (255, '', unreachable)
    run.table[('gh', '--version')] = FileNotFoundError('gh')
    assert doc.exit_code(doctor(run, tmp_path).checks()) == errors.ENVIRONMENT


def test_disk(run, tmp_path):
    def usage(path):
        return (10 << 30, 9 << 30, 1 << 29)

    finding = by_check(doctor(run, tmp_path, disk_usage=usage).checks())['disk']
    assert finding.status == 'warning'
    finding = by_check(doctor(run, tmp_path, disk_usage=usage, need_bytes=1 << 30).checks())[
        'disk'
    ]
    assert (finding.status, finding.code) == ('error', errors.ENVIRONMENT)
    assert '1.0 GiB' in finding.message


def test_cli(monkeypatch, tmp_path, run):
    monkeypatch.setattr(doc, 'Doctor', functools.partial(doc.Doctor, run=run, http_get=http()))
    monkeypatch.delenv('GIN_TOKEN', raising=False)
    result = CliRunner().invoke(cli, ['doctor', '--workdir', str(tmp_path), '--format', 'json'])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report['summary'] == {'ok': 7, 'warning': 0, 'error': 0, 'skipped': 1}
    assert [c['check'] for c in report['checks']] == [
        'git', 'git-annex', 'identity', 'gh', 'github', 'gin-ssh', 'gin-token', 'disk',
    ]  # fmt: skip

    run.table[SSH] = (255, '', 'git@gin.g-node.org: Permission denied (publickey).')
    result = CliRunner().invoke(cli, ['doctor', '--workdir', str(tmp_path)])
    assert result.exit_code == errors.ENVIRONMENT
    assert 'error    gin-ssh' in result.output
    assert 'To fix it: Add your public SSH key' in result.output
    assert result.output.rstrip().endswith('fix the errors before running tfmgr add.')
