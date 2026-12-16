"""GitHub, through the GitHub CLI (``gh``): repositories, forks and pull requests.

``gh`` holds the only GitHub credentials tfmgr uses: its API calls go through ``gh api``,
and git pushes over HTTPS with ``gh auth git-credential`` as its only credential helper
(no token is asked for, and the user's SSH setup does not matter).

The body of a pull request that tfmgr opens is a block between two markers; reruns
replace that block and leave any other text of the body as it is:

>>> body = set_block('Thanks!', block('Old'))
>>> body
'Thanks!\\n\\n<!-- tfmgr:begin -->\\nOld\\n<!-- tfmgr:end -->\\n'
>>> set_block(body, block('New'))
'Thanks!\\n\\n<!-- tfmgr:begin -->\\nNew\\n<!-- tfmgr:end -->\\n'
>>> set_block('', block('New'))
'<!-- tfmgr:begin -->\\nNew\\n<!-- tfmgr:end -->\\n'
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from . import errors
from .io import CommandError, run_command

GITHUB = 'https://github.com'
BEGIN = '<!-- tfmgr:begin -->'
END = '<!-- tfmgr:end -->'
_BLOCK = re.compile(f'{re.escape(BEGIN)}.*?{re.escape(END)}\n?', re.S)
#: Seconds between the checks that a new fork is ready (about two minutes in all)
FORK_WAIT = (1, 2, 4, 8, 15, 30, 30, 30)
#: git's options to authenticate with gh, and nothing else, over HTTPS
GH_CREDENTIALS = ('-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential')


def repo_url(full_name: str) -> str:
    return f'{GITHUB}/{full_name}.git'


def block(text: str) -> str:
    """``text`` between tfmgr's markers."""
    return f'{BEGIN}\n{text.strip()}\n{END}\n'


def set_block(body: str, new: str) -> str:
    """``body`` with its tfmgr block replaced by ``new`` (appended if it has none)."""
    if _BLOCK.search(body):
        return _BLOCK.sub(lambda _: new, body, count=1)
    return f'{body.rstrip()}\n\n{new}' if body.strip() else new


@dataclass
class GitHub:
    """The calls of ``tfmgr add`` to GitHub (``run`` is replaced in tests)."""

    env: dict | None = None
    """Environment of ``gh`` and git (``GH_TOKEN``, when a token was given)."""
    run: Callable = run_command
    sleep: Callable[[float], None] = time.sleep

    def api(self, path: str, method: str = 'GET', payload: dict | None = None, missing_ok=False):
        """The JSON answer of ``gh api`` (``None`` for 404 with ``missing_ok``)."""
        cmd = ['gh', 'api', '-X', method, '-H', 'Accept: application/vnd.github+json', path]
        if payload is not None:
            cmd += ['--input', '-']
        proc = self.run(
            cmd,
            env=self.env,
            check=False,
            input=None if payload is None else json.dumps(payload),
        )
        if proc.returncode:
            message = (proc.stderr or proc.stdout or '').strip()
            if missing_ok and 'HTTP 404' in message:
                return None
            raise CommandError(f'`gh api -X {method} {path}` failed: {message}')
        return json.loads(proc.stdout) if proc.stdout.strip() else None

    def login(self) -> str:
        return self.api('user')['login']

    def repo(self, full_name: str) -> dict | None:
        return self.api(f'repos/{full_name}', missing_ok=True)

    def create_repo(self, name: str, description: str) -> dict:
        payload = {'name': name, 'description': description[:350], 'private': False}
        return self.api('user/repos', 'POST', payload)

    def find_fork(self, upstream: str, owner: str) -> str | None:
        """The fork of ``upstream`` that ``owner`` has, whatever its name."""
        page = 1
        while True:
            forks = self.api(f'repos/{upstream}/forks?per_page=100&page={page}') or []
            for fork in forks:
                if fork['owner']['login'].lower() == owner.lower():
                    return fork['full_name']
            if len(forks) < 100:
                return None
            page += 1

    def fork(self, upstream: str, owner: str) -> str:
        """The name of ``owner``'s fork of ``upstream``, created if needed, once it is ready."""
        found = self.find_fork(upstream, owner)
        if found:
            return found
        created = self.api(f'repos/{upstream}/forks', 'POST', {'default_branch_only': False})
        name = created['full_name']
        for delay in (*FORK_WAIT, None):
            if self.api(f'repos/{name}/branches?per_page=1', missing_ok=True):
                return name
            if delay is None:
                break
            self.sleep(delay)
        raise errors.RemoteError(
            f'GitHub is still creating your fork, {name}.', 'Run tfmgr add again in a few minutes.'
        )

    def pulls(self, upstream: str, owner: str, branch: str) -> list[dict]:
        """The pull requests on ``upstream`` from the branch ``branch`` of ``owner``.

        Open ones first, then the most recent. Both the owner and the branch must match:
        other accounts may have branches of the same name.
        """
        found = self.api(f'repos/{upstream}/pulls?state=all&head={owner}:{branch}&per_page=100')
        mine = []
        for pull in found or []:
            head = pull.get('head') or {}
            repo = head.get('repo') or {}
            login = (repo.get('owner') or {}).get('login', '')
            if login.lower() == owner.lower() and head.get('ref') == branch:
                mine.append(pull)
        return sorted(mine, key=lambda p: (p.get('state') != 'open', -p['number']))

    def create_pull(self, upstream: str, title: str, head: str, base: str, body: str) -> dict:
        payload = {'title': title, 'head': head, 'base': base, 'body': body}
        return self.api(f'repos/{upstream}/pulls', 'POST', payload)

    def update_body(self, upstream: str, number: int, body: str) -> dict:
        return self.api(f'repos/{upstream}/pulls/{number}', 'PATCH', {'body': body})

    def git(self, repo: Path | str, *args: str, check: bool = True):
        """git, authenticated by gh for HTTPS remotes, never prompting."""
        env = {**(self.env or {}), 'GIT_TERMINAL_PROMPT': '0'}
        return self.run(
            ['git', '-C', os.fspath(repo), *GH_CREDENTIALS, *args], env=env, check=check
        )

    def push(self, repo: Path | str, remote: str, refspecs: Iterable[str]) -> None:
        proc = self.git(repo, 'push', remote, *refspecs, check=False)
        if proc.returncode == 0:
            return
        message = (proc.stderr or proc.stdout or '').strip()
        if 'workflow' in message and 'scope' in message:
            raise errors.EnvironmentProblem(
                f'GitHub refused the push to {remote}: {message}',
                'gh auth refresh --hostname github.com --scopes workflow',
            )
        if re.search(r'\[rejected\]|non-fast-forward|fetch first', message):
            raise errors.UserError(
                f'{remote} has commits that this dataset does not have: {message}',
                'The repository on GitHub was not made from this dataset (an earlier run whose '
                'work directory is gone?). Delete it on GitHub, or run tfmgr add with the '
                '--workdir of that earlier run.',
            )
        raise CommandError(f'`git push {remote}` failed: {message}')
