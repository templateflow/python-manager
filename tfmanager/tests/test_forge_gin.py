"""GitHub through gh (``tfmanager.forge``) and GIN's API (``tfmanager.gin``), stubbed."""

from __future__ import annotations

import json
import subprocess

import pytest

from tfmanager import errors, forge
from tfmanager import gin as gin_mod
from tfmanager.gin import Gin
from tfmanager.io import CommandError


def gh(answers: dict):
    """A ``run`` for :class:`forge.GitHub`: ``{path: (code, stdout, stderr)}``."""
    calls = []

    def run(cmd, env=None, check=True, input=None, **kwargs):  # noqa: A002
        path = cmd[-3] if cmd[-2:] == ['--input', '-'] else cmd[-1]
        calls.append((cmd[3], path, input))
        code, out, err = answers[path]
        return subprocess.CompletedProcess(cmd, code, out, err)

    run.calls = calls
    return run


def test_api_errors():
    run = gh({'repos/a/b': (1, '', 'gh: Not Found (HTTP 404)'), 'user': (1, '', 'HTTP 502')})
    github = forge.GitHub(run=run)
    assert github.repo('a/b') is None
    with pytest.raises(CommandError, match='HTTP 502'):
        github.login()


def test_fork_is_found_on_any_page():
    first = [{'full_name': f'u{i}/templateflow', 'owner': {'login': f'u{i}'}} for i in range(100)]
    second = [{'full_name': 'Someone/my-fork', 'owner': {'login': 'Someone'}}]
    run = gh(
        {
            'repos/t/t/forks?per_page=100&page=1': (0, json.dumps(first), ''),
            'repos/t/t/forks?per_page=100&page=2': (0, json.dumps(second), ''),
        }
    )
    assert forge.GitHub(run=run).fork('t/t', 'someone') == 'Someone/my-fork'
    assert all(method == 'GET' for method, _, _ in run.calls)


def test_pulls_match_owner_and_branch():
    def pull(number, owner, ref, state='open'):
        repo = {'full_name': f'{owner}/x', 'owner': {'login': owner}}
        return {'number': number, 'state': state, 'head': {'ref': ref, 'repo': repo}}

    found = [
        pull(1, 'me', 'pr/tpl-X', 'closed'),
        pull(2, 'other', 'pr/tpl-X'),
        pull(3, 'me', 'pr/tpl-Y'),
        pull(4, 'me', 'pr/tpl-X'),
        {'number': 5, 'state': 'open', 'head': {'ref': 'pr/tpl-X', 'repo': None}},  # deleted
    ]
    run = gh(
        {'repos/t/t/pulls?state=all&head=me:pr/tpl-X&per_page=100': (0, json.dumps(found), '')}
    )
    assert [p['number'] for p in forge.GitHub(run=run).pulls('t/t', 'me', 'pr/tpl-X')] == [4, 1]


def test_payloads_go_through_standard_input():
    run = gh({'repos/t/t/pulls/7': (0, '{}', '')})
    forge.GitHub(run=run).update_body('t/t', 7, 'text')
    assert run.calls == [('PATCH', 'repos/t/t/pulls/7', '{"body": "text"}')]


def http(answers: dict):
    calls = []

    def request(method, url, headers, data=None):
        calls.append((method, url, headers.get('Authorization'), data))
        answer = answers[(method, url.split('/api/v1/')[1])]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    request.calls = calls
    return request


def test_gin_user_and_repositories():
    request = http(
        {
            ('GET', 'user'): (200, b'{"login": "jane"}'),
            ('GET', 'repos/jane/tpl-X'): (404, b''),
            ('POST', 'user/repos'): (201, b'{}'),
        }
    )
    gin = Gin(token='t', http=request)
    assert gin.user() == 'jane'
    assert not gin.exists('jane', 'tpl-X')
    gin.create('tpl-X', 'A template')
    assert [c[2] for c in request.calls] == ['token t', None, 'token t']  # existence: anonymous
    assert json.loads(request.calls[-1][3]) == {
        'name': 'tpl-X',
        'description': 'A template',
        'private': False,
    }


@pytest.mark.parametrize(
    ('answer', 'kind'),
    [
        ((401, b''), errors.EnvironmentProblem),
        ((503, b''), errors.RemoteError),
        (OSError('unreachable'), errors.RemoteError),
    ],
)
def test_gin_failures(answer, kind):
    with pytest.raises(kind):
        Gin(token='t', http=http({('GET', 'user'): answer})).user()


def test_gin_repository_that_exists_is_fine():
    Gin(token='t', http=http({('POST', 'user/repos'): (409, b'')})).create('tpl-X', '')
    with pytest.raises(errors.RemoteError):
        Gin(token='t', http=http({('POST', 'user/repos'): (400, b'bad')})).create('tpl-X', '')


def test_gin_token_is_needed_to_create():
    with pytest.raises(errors.EnvironmentProblem, match='GIN token'):
        Gin(http=http({})).create('tpl-X', '')


def test_contributor_source_in_remote_log():
    url = 'https://gin.g-node.org/jdoe/tpl-X'
    log = (
        f'1a autoenable=true location={url} name=gin-jane type=git timestamp=1s\n'
        '2b location=https://gin.g-node.org/templateflow/tpl-X name=gin-src type=git\n'
        '3c location=/data/elsewhere name=local type=git\n'
        '4d name=web type=web\n'
    )
    recorded = gin_mod.sources(log)
    assert recorded == {'gin-jane': url, 'gin-src': 'https://gin.g-node.org/templateflow/tpl-X'}
    # GIN's login may differ from GitHub's: the name is the GitHub login's
    assert gin_mod.contributor_source(recorded, 'jane', 'tpl-X') == ('gin-jane', url)
    # TemplateFlow's GIN is never the contributor's; nor another template's repository
    assert gin_mod.contributor_source(recorded, 'john', 'tpl-X') is None
    assert gin_mod.contributor_source({'gin-src': url}, 'jane', 'tpl-Y') is None
    # tfmanager 26.0 named the contributor's gin-src; gin-<login> comes first
    assert gin_mod.contributor_source({'gin-src': url}, 'jane', 'tpl-X') == ('gin-src', url)
    both = {'gin-src': url, 'gin-jane': f'{url}/'}
    assert gin_mod.contributor_source(both, 'jane', 'tpl-X') == ('gin-jane', f'{url}/')
