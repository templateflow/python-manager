"""A stand-in for the GitHub CLI (``gh``), for the tests of ``tfmgr add``.

Run as ``gh`` (through a shim on ``PATH``), it answers the calls tfmgr makes from a JSON
state file (``$FAKE_GH_STATE``), and keeps repositories as bare git repositories under
``$FAKE_GH_ROOT`` (``<owner>/<name>.git``), which git reaches through
``url.<root>/.insteadOf=https://github.com/``. Standard library only.

State keys: ``login``; ``scopes``; ``forks`` (``{upstream: [full names]}``); ``pulls``;
``fail`` (``{"METHOD path": message}``: the call fails with that message); ``fork_delay``
(how many checks a new fork answers with no branches); ``calls`` (the calls made).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.parse
from pathlib import Path


def _git(*args: str) -> str:
    return subprocess.run(['git', *args], check=True, capture_output=True, text=True).stdout  # noqa: S603


class Fake:
    def __init__(self):
        self.path = Path(os.environ['FAKE_GH_STATE'])
        self.root = Path(os.environ['FAKE_GH_ROOT'])
        self.state = json.loads(self.path.read_text())

    def save(self) -> None:
        self.path.write_text(json.dumps(self.state, indent=1))

    def repo_dir(self, full_name: str) -> Path:
        return self.root / f'{full_name}.git'

    def repo(self, full_name: str) -> dict:
        owner, name = full_name.split('/')
        info = {'full_name': full_name, 'name': name, 'owner': {'login': owner}, 'fork': False}
        for upstream, forks in self.state.get('forks', {}).items():
            if full_name in forks:
                info.update(fork=True, parent={'full_name': upstream})
        return info

    def pull_json(self, pull: dict) -> dict:
        return {
            'number': pull['number'],
            'html_url': f'https://github.com/{pull["repo"]}/pull/{pull["number"]}',
            'state': pull['state'],
            'merged_at': pull.get('merged_at'),
            'title': pull['title'],
            'body': pull['body'],
            'base': {'ref': pull['base']},
            'head': {
                'ref': pull['head_ref'],
                'repo': {
                    'full_name': pull.get('head_repo', f'{pull["head_owner"]}/templateflow'),
                    'owner': {'login': pull['head_owner']},
                },
            },
        }

    # gh api -----------------------------------------------------------------------------

    def api(self, method: str, path: str, payload: dict | None):
        parsed = urllib.parse.urlsplit(path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        parts = parsed.path.strip('/').split('/')
        login = self.state['login']
        if parts == ['user'] and method == 'GET':
            return {'login': login}
        if parts == ['user', 'repos'] and method == 'POST':
            full_name = f'{login}/{payload["name"]}'
            if self.repo_dir(full_name).exists():
                raise Failure('HTTP 422: name already exists on this account')
            _git('init', '-q', '--bare', str(self.repo_dir(full_name)))
            self.state.setdefault('created', []).append(full_name)
            return self.repo(full_name)
        if parts[0] != 'repos' or len(parts) < 3:
            raise Failure(f'fake gh: unknown path {path}')
        full_name = '/'.join(parts[1:3])
        rest = parts[3:]
        if not self.repo_dir(full_name).exists():
            raise Failure('gh: Not Found (HTTP 404)')
        if not rest and method == 'GET':
            return self.repo(full_name)
        if rest == ['forks'] and method == 'GET':
            forks = self.state.get('forks', {}).get(full_name, [])
            per_page, page = int(query.get('per_page', 30)), int(query.get('page', 1))
            chunk = forks[(page - 1) * per_page : page * per_page]
            return [{'full_name': f, 'owner': {'login': f.split('/')[0]}} for f in chunk]
        if rest == ['forks'] and method == 'POST':
            forks = self.state.setdefault('forks', {}).setdefault(full_name, [])
            mine = [f for f in forks if f.split('/')[0] == login]
            if mine:
                return self.repo(mine[0])
            fork = f'{login}/{parts[2]}'
            _git('clone', '-q', '--bare', str(self.repo_dir(full_name)), str(self.repo_dir(fork)))
            forks.append(fork)
            self.state['not_ready'] = {fork: self.state.get('fork_delay', 0)}
            return self.repo(fork)
        if rest == ['branches'] and method == 'GET':
            waiting = self.state.get('not_ready', {})
            if waiting.get(full_name):
                waiting[full_name] -= 1
                return []
            refs = _git('-C', str(self.repo_dir(full_name)), 'for-each-ref', 'refs/heads')
            return [{'name': line.split('refs/heads/')[1]} for line in refs.splitlines()]
        if rest == ['pulls'] and method == 'GET':
            # Filters by branch name only (GitHub also filters by owner): tfmgr must check
            branch = query.get('head', ':').split(':', 1)[1]
            wanted = query.get('state', 'open')
            return [
                self.pull_json(p)
                for p in self.state.get('pulls', [])
                if p['repo'] == full_name
                and p['head_ref'] == branch
                and wanted in ('all', p['state'])
            ]
        if rest == ['pulls'] and method == 'POST':
            owner, branch = payload['head'].split(':', 1)
            pulls = self.state.setdefault('pulls', [])
            forks = self.state.get('forks', {}).get(full_name, [])
            pull = {
                'head_repo': next(f for f in forks if f.split('/')[0] == owner),
                'number': 300 + len(pulls),
                'repo': full_name,
                'state': 'open',
                'title': payload['title'],
                'body': payload['body'],
                'base': payload['base'],
                'head_owner': owner,
                'head_ref': branch,
            }
            pulls.append(pull)
            return self.pull_json(pull)
        if len(rest) == 2 and rest[0] == 'pulls':
            for pull in self.state.get('pulls', []):
                if pull['repo'] == full_name and pull['number'] == int(rest[1]):
                    if method == 'PATCH':
                        pull.update(payload)
                    return self.pull_json(pull)
            raise Failure('gh: Not Found (HTTP 404)')
        raise Failure(f'fake gh: unknown call {method} {path}')


class Failure(Exception):
    pass


def main(argv: list[str]) -> int:
    fake = Fake()
    if argv[:1] == ['--version']:
        print('gh version 2.86.0 (fake)')
        return 0
    if argv[:2] == ['auth', 'status']:
        entry = {
            'state': 'success',
            'active': True,
            'host': 'github.com',
            'login': fake.state['login'],
            'scopes': fake.state.get('scopes', 'repo, workflow'),
        }
        print(json.dumps({'hosts': {'github.com': [entry]}}))
        return 0
    if argv[:1] != ['api']:
        print(f'fake gh: unsupported {argv}', file=sys.stderr)
        return 2
    method, path, payload, args = 'GET', None, None, argv[1:]
    while args:
        arg = args.pop(0)
        if arg == '-X':
            method = args.pop(0)
        elif arg == '-H':
            args.pop(0)
        elif arg == '--input':
            source = args.pop(0)
            payload = json.loads(sys.stdin.read() if source == '-' else Path(source).read_text())
        else:
            path = arg
    call = f'{method} /{urllib.parse.urlsplit(path).path.lstrip("/")}'
    fake.state.setdefault('calls', []).append(call)
    try:
        message = fake.state.get('fail', {}).get(call)
        if message:
            raise Failure(message)
        answer = fake.api(method, path, payload)
    except Failure as exc:
        fake.save()
        print(str(exc), file=sys.stderr)
        return 1
    fake.save()
    print(json.dumps(answer))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
