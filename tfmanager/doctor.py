"""``tfmgr doctor``: check what ``tfmgr add`` needs, before it starts.

Each check gives a :class:`Finding`: ``ok``; ``warning`` (``tfmgr add`` can go on);
``error`` (it cannot), with the exit code of its kind (:mod:`tfmanager.errors`: 3 for the
environment, such as a tool, a credential or the disk, and 4 for a service that could not
be reached); or ``skipped``. The checks change nothing.

>>> parse_version('git version 2.39.3 (Apple Git-145)')
(2, 39, 3)
>>> parse_version('10.20220504-g35cafb7')
(10, 20220504)
>>> parse_version('no digits') is None
True
>>> human_size(5 * 2**30 + 2**29)
'5.5 GiB'
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import errors
from .io import run_command

GIN_HOST = 'gin.g-node.org'
GIN_API = f'https://{GIN_HOST}/api/v1'
GIN_SSH_KEYS = f'https://{GIN_HOST}/user/settings/ssh'
GIN_TOKENS = f'https://{GIN_HOST}/user/settings/applications'
GIN_CONTACT = f'https://{GIN_HOST}/G-Node/Info/wiki/contact'
#: GIN's own client, whose ``HostKey`` is the SSH host key of gin.g-node.org
GIN_CLIENT_CONFIG = 'https://github.com/G-Node/gin-cli/blob/master/ginclient/config/config.go'
#: How to trust GIN's SSH host key, once it is checked (tfmgr doctor changes nothing)
TRUST_GIN = (
    f'Connect once with `ssh -o HostKeyAlgorithms=ecdsa-sha2-nistp256 -T git@{GIN_HOST}`, '
    "and answer yes only if the fingerprint it shows is that of the host key GIN's own "
    f'client trusts: copy the HostKey value of {GIN_CLIENT_CONFIG} into a file, and '
    '`ssh-keygen -lf <that file>` shows its fingerprint. Then run tfmgr doctor again.'
)
#: ``git init --initial-branch``
MIN_GIT = (2, 28)
#: The minimum of DataLad 1.x (when DataLad is installed, its own minimum applies)
MIN_ANNEX = (10, 20230126)
#: Without the space ``tfmgr add`` needs, warn below this much free space
LOW_DISK = 1 << 30
TIMEOUT = 60
STATUSES = ('ok', 'warning', 'error', 'skipped')


def parse_version(text: str) -> tuple[int, ...] | None:
    """The first dotted version number of ``text``."""
    match = re.search(r'(\d+)\.(\d+)(?:\.(\d+))?', text)
    return tuple(int(n) for n in match.groups() if n is not None) if match else None


def min_annex() -> tuple[int, ...]:
    """The oldest git-annex that the installed DataLad works with."""
    try:
        from datalad.support.annexrepo import AnnexRepo
    except ImportError:
        return MIN_ANNEX
    return parse_version(str(AnnexRepo.GIT_ANNEX_MIN_VERSION)) or MIN_ANNEX


def human_size(size: float) -> str:
    for unit in ('B', 'KiB', 'MiB', 'GiB'):
        if size < 1024 or unit == 'GiB':
            break
        size /= 1024
    return f'{size:.1f} {unit}' if unit != 'B' else f'{int(size)} B'


@dataclass
class Finding:
    """The result of one check."""

    check: str
    status: str
    message: str
    fix: str = ''
    code: int = errors.OK
    """The exit code of an error (``OK`` otherwise)."""
    details: dict = field(default_factory=dict)

    @classmethod
    def ok(cls, check: str, message: str, **details) -> Finding:
        return cls(check, 'ok', message, details=details)

    @classmethod
    def warning(cls, check: str, message: str, fix: str = '', **details) -> Finding:
        return cls(check, 'warning', message, fix, details=details)

    @classmethod
    def error(cls, check: str, message: str, fix: str = '', code: int = errors.ENVIRONMENT):
        return cls(check, 'error', message, fix, code)

    @classmethod
    def skipped(cls, check: str, message: str) -> Finding:
        return cls(check, 'skipped', message)


def _http_get(url: str, headers: dict, timeout: float = 30) -> tuple[int, bytes]:
    """``(status, body)`` of a GET; network failures raise :class:`OSError`."""
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 (https only)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _run(cmd: list[str], env: dict | None = None, timeout: float = TIMEOUT):
    return run_command(cmd, env=env, check=False, timeout=timeout)


@dataclass
class Doctor:
    """The checks of ``tfmgr doctor``; ``run`` and ``http_get`` are replaced in tests."""

    workdir: Path = Path('.')
    gin_token: str | None = None
    need_bytes: int = 0
    """The space ``tfmgr add`` needs in ``workdir`` (0: unknown)."""
    gh_env: dict | None = None
    """Environment for ``gh`` (``GH_TOKEN``)."""
    run: Callable[..., subprocess.CompletedProcess] = _run
    http_get: Callable[..., tuple[int, bytes]] = _http_get
    disk_usage: Callable[[Path], tuple] = shutil.disk_usage

    def checks(self) -> list[Finding]:
        found = [self.git(), self.git_annex(), self.identity(), self.gh()]
        found.append(self.github() if found[-1].status == 'ok' else self._needs('github', 'gh'))
        found += [self.gin_ssh(), self.gin_token_check(), self.disk()]
        return found

    @staticmethod
    def _needs(check: str, other: str) -> Finding:
        return Finding.skipped(check, f'Not checked: {other} is needed.')

    def _command(self, check: str, cmd: list[str], env: dict | None = None, **kwargs):
        """``(process, None)``, or ``(None, finding)`` when the command cannot run."""
        try:
            return self.run(cmd, env=env, **kwargs), None
        except FileNotFoundError:
            return None, Finding.error(check, f'{cmd[0]} is not installed.', INSTALL[cmd[0]])
        except subprocess.TimeoutExpired:
            return None, Finding.error(
                check, f'`{" ".join(cmd)}` did not answer in time.', code=errors.REMOTE
            )

    # Tools ------------------------------------------------------------------------------

    def git(self) -> Finding:
        proc, failed = self._command('git', ['git', '--version'])
        if failed:
            return failed
        version = parse_version(proc.stdout)
        if proc.returncode or version is None:
            return Finding.error('git', f'git does not work: {_output(proc)}', INSTALL['git'])
        text = '.'.join(map(str, version))
        if version < MIN_GIT:
            return Finding.error(
                'git',
                f'git {text} is too old (tfmgr needs {".".join(map(str, MIN_GIT))} or newer).',
                INSTALL['git'],
            )
        return Finding.ok('git', f'git {text}', version=text)

    def git_annex(self) -> Finding:
        proc, failed = self._command('git-annex', ['git', 'annex', 'version', '--raw'])
        if failed:
            return failed
        version = parse_version(proc.stdout)
        if proc.returncode or version is None:
            return Finding.error('git-annex', 'git-annex is not installed.', INSTALL['git-annex'])
        text = proc.stdout.strip().split('-')[0]
        minimum = min_annex()
        if version < minimum:
            return Finding.error(
                'git-annex',
                f'git-annex {text} is too old (DataLad needs '
                f'{".".join(map(str, minimum))} or newer).',
                INSTALL['git-annex'],
            )
        return Finding.ok('git-annex', f'git-annex {text}', version=text)

    def identity(self) -> Finding:
        values = {}
        for key, var in (('name', 'GIT_AUTHOR_NAME'), ('email', 'GIT_AUTHOR_EMAIL')):
            values[key] = os.getenv(var, '').strip()
            if not values[key]:
                proc, failed = self._command('identity', ['git', 'config', '--get', f'user.{key}'])
                if failed:
                    return self._needs('identity', 'git')
                values[key] = proc.stdout.strip() if proc.returncode == 0 else ''
        missing = [key for key, value in values.items() if not value]
        if missing:
            commands = [f'git config --global user.{key} "Your {key.title()}"' for key in missing]
            return Finding.error(
                'identity',
                f'git does not know your {" and ".join(missing)} (it signs your commits).',
                ', and '.join(f'`{c}`' for c in commands),
            )
        return Finding.ok('identity', f'{values["name"]} <{values["email"]}>', **values)

    def gh(self) -> Finding:
        proc, failed = self._command('gh', ['gh', '--version'], env=self.gh_env)
        if failed:
            return failed
        version = parse_version(proc.stdout)
        if proc.returncode or version is None:
            return Finding.error('gh', f'gh does not work: {_output(proc)}', INSTALL['gh'])
        text = '.'.join(map(str, version))
        return Finding.ok('gh', f'gh {text}', version=text)

    # Accounts ---------------------------------------------------------------------------

    def github(self) -> Finding:
        """Whether ``gh`` is logged in to github.com, as whom, and with which scopes."""
        account, failed = self._github_account()
        if failed:
            return failed
        login, scopes = account['login'], account['scopes']
        details = {'login': login, 'scopes': sorted(scopes) if scopes is not None else None}
        if scopes is None or not scopes:
            return Finding.warning(
                'github',
                f'Logged in to github.com as {login}; the permissions of its token are unknown '
                '(a fine-grained token needs to fork, create repositories and push).',
                **details,
            )
        if not scopes & {'repo', 'public_repo'}:
            return Finding(
                'github',
                'error',
                f'The GitHub token of {login} cannot create repositories or push '
                f'(its scopes: {", ".join(sorted(scopes))}).',
                'gh auth refresh --hostname github.com --scopes repo',
                errors.ENVIRONMENT,
                details,
            )
        if 'workflow' not in scopes:
            return Finding.warning(
                'github',
                f'Logged in to github.com as {login}, without the workflow scope: GitHub may '
                'refuse to update your fork of templateflow/templateflow when its workflows '
                'are behind.',
                'gh auth refresh --hostname github.com --scopes workflow',
                **details,
            )
        return Finding.ok('github', f'Logged in to github.com as {login}', **details)

    def _github_account(self) -> tuple[dict | None, Finding | None]:
        cmd = ['gh', 'auth', 'status', '--hostname', 'github.com', '--active']
        proc, failed = self._command('github', [*cmd, '--json', 'hosts'], env=self.gh_env)
        if failed:
            return None, failed
        output = _output(proc)
        if proc.returncode == 0:
            try:
                entries = json.loads(proc.stdout)['hosts'].get('github.com') or []
            except (ValueError, KeyError, AttributeError):
                entries = None
            if entries is not None:
                return self._account_from_json(entries)
        if 'unknown flag' not in output:
            return None, self._not_logged_in(output)
        # gh older than 2.7x: no --json
        proc, failed = self._command('github', cmd[:-1], env=self.gh_env)
        if failed:
            return None, failed
        output = _output(proc, both=True)
        login = re.search(r'Logged in to github\.com (?:account|as) (\S+)', output)
        if proc.returncode or not login:
            return None, self._not_logged_in(output)
        scopes = re.search(r'Token scopes: (.*)', output)
        return {'login': login[1], 'scopes': _scopes(scopes[1]) if scopes else None}, None

    def _account_from_json(self, entries: list) -> tuple[dict | None, Finding | None]:
        active = [e for e in entries if e.get('active')] or entries
        if not active:
            return None, self._not_logged_in('')
        entry = active[0]
        if entry.get('state') == 'timeout':
            return None, Finding.error(
                'github',
                'github.com did not answer: the login cannot be checked.',
                code=errors.REMOTE,
            )
        if entry.get('state') != 'success':
            return None, self._not_logged_in(entry.get('error', ''))
        scopes = entry.get('scopes')
        return {'login': entry['login'], 'scopes': _scopes(scopes) if scopes else set()}, None

    @staticmethod
    def _not_logged_in(output: str) -> Finding:
        if errors.classify(output) is errors.RemoteError:
            return Finding.error(
                'github', f'github.com could not be reached: {output}', code=errors.REMOTE
            )
        message = 'gh is not logged in to github.com'
        return Finding.error(
            'github',
            f'{message}: {output}' if output else f'{message}.',
            'gh auth login --hostname github.com --git-protocol https --web',
        )

    def gin_ssh(self) -> Finding:
        """Whether GIN accepts this machine's SSH key (git-annex uploads to GIN over SSH)."""
        cmd = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', '-T', f'git@{GIN_HOST}']
        proc, failed = self._command('gin-ssh', cmd)
        if failed:
            if failed.code == errors.REMOTE:
                failed.message = f'{GIN_HOST} did not answer over SSH (port 22).'
                failed.fix = SSH_BLOCKED
            return failed
        output = _output(proc, both=True)
        if 'successfully authenticated' in output:
            return Finding.ok('gin-ssh', f'GIN accepts your SSH key ({GIN_HOST})')
        if 'IDENTIFICATION HAS CHANGED' in output:
            return Finding.error(
                'gin-ssh',
                f'The SSH host key of {GIN_HOST} is not the one this machine knows.',
                f'Do not connect until GIN confirms a new key (ask at {GIN_CONTACT}). Once '
                f'it does, `ssh-keygen -R {GIN_HOST}` forgets the old key. {TRUST_GIN}',
            )
        if 'Host key verification failed' in output:
            return Finding.error(
                'gin-ssh',
                f'The SSH host key of {GIN_HOST} is not known on this machine.',
                TRUST_GIN,
            )
        if 'Permission denied' in output:
            return Finding.error(
                'gin-ssh',
                'GIN refused your SSH key: the data are uploaded to GIN over SSH.',
                f'Add your public SSH key (for example ~/.ssh/id_ed25519.pub; '
                f'`ssh-keygen -t ed25519` creates one) at {GIN_SSH_KEYS}.',
            )
        if errors.classify(output) is errors.RemoteError or proc.returncode == 255:
            return Finding.error(
                'gin-ssh',
                f'{GIN_HOST} could not be reached over SSH: {output}',
                SSH_BLOCKED,
                errors.REMOTE,
            )
        return Finding.error('gin-ssh', f'SSH to {GIN_HOST} failed: {output}')

    def gin_token_check(self) -> Finding:
        if not self.gin_token:
            return Finding.skipped(
                'gin-token',
                'No GIN token given: it is needed only to create the GIN repository '
                '(--gin-token, or GIN_TOKEN).',
            )
        headers = {'Authorization': f'token {self.gin_token}', 'Accept': 'application/json'}
        try:
            status, body = self.http_get(f'{GIN_API}/user', headers)
        except OSError as exc:
            return Finding.error(
                'gin-token', f'GIN could not be reached: {exc}', code=errors.REMOTE
            )
        if status in (401, 403):
            return Finding.error(
                'gin-token', 'GIN refused the token.', f'Create a new token at {GIN_TOKENS}.'
            )
        if status != 200:
            return Finding.error(
                'gin-token', f'GIN answered {status} to the token check.', code=errors.REMOTE
            )
        try:
            user = json.loads(body)
            login = user.get('login') or user['username']
        except (ValueError, KeyError, AttributeError):
            return Finding.error('gin-token', 'GIN gave an unexpected answer.', code=errors.REMOTE)
        return Finding.ok('gin-token', f'GIN token of {login}', login=login)

    def disk(self) -> Finding:
        where = Path(self.workdir).absolute()
        while not where.exists() and where.parent != where:
            where = where.parent
        try:
            free = self.disk_usage(where)[2]
        except OSError as exc:
            return Finding.error('disk', f'The free space in {where} is unknown: {exc}')
        details = {'path': str(where), 'free': free, 'needed': self.need_bytes}
        text = f'{human_size(free)} free in {where}'
        if self.need_bytes and free < self.need_bytes:
            return Finding(
                'disk',
                'error',
                f'{text}; tfmgr add needs about {human_size(self.need_bytes)}.',
                'Free some space, or give --workdir on another disk.',
                errors.ENVIRONMENT,
                details,
            )
        if not self.need_bytes and free < LOW_DISK:
            return Finding.warning('disk', f'Only {text}.', **details)
        return Finding.ok('disk', text, **details)


INSTALL = {
    'git': 'Install git (https://git-scm.com/downloads), version 2.28 or newer.',
    'git-annex': 'Install git-annex (https://git-annex.branchable.com/install/).',
    'gh': 'Install the GitHub CLI (https://cli.github.com), then run `gh auth login`.',
    'ssh': 'Install OpenSSH (the ssh command).',
}
SSH_BLOCKED = (
    'Check your connection; a firewall may block SSH (port 22) to gin.g-node.org. Then run again.'
)


def _scopes(text: str) -> set[str]:
    return {s.strip(' \'"') for s in text.split(',') if s.strip(' \'"')}


def _output(proc: subprocess.CompletedProcess, both: bool = False) -> str:
    text = f'{proc.stdout or ""}\n{proc.stderr or ""}' if both else proc.stderr or proc.stdout
    return (text or '').strip()


def exit_code(findings: Iterable[Finding]) -> int:
    """The exit code of the worst error (0 with warnings only)."""
    return errors.worst(f.code for f in findings if f.status == 'error')


def counts(findings: list[Finding]) -> dict[str, int]:
    return {status: sum(f.status == status for f in findings) for status in STATUSES}


def render(findings: list[Finding], fmt: str = 'human') -> str:
    if fmt == 'json':
        return json.dumps(
            {
                'exit_code': exit_code(findings),
                'summary': counts(findings),
                'checks': [asdict(f) for f in findings],
            },
            indent=2,
        )
    width = max(len(f.check) for f in findings) + 2
    lines = []
    for f in findings:
        lines.append(f'{f.status:<9}{f.check:<{width}}{f.message}')
        if f.fix:
            lines.append(f'{"":<{9 + width}}To fix it: {f.fix}')
    lines.append('')
    lines.append(summary(findings))
    return '\n'.join(lines)


def summary(findings: list[Finding]) -> str:
    n = counts(findings)
    if not n['error']:
        warned = f' ({n["warning"]} warnings)' if n['warning'] else ''
        return f'Ready: tfmgr add can go on{warned}.'
    return (
        f'{n["error"]} {"error" if n["error"] == 1 else "errors"}, '
        f'{n["warning"]} {"warning" if n["warning"] == 1 else "warnings"}: '
        'fix the errors before running tfmgr add.'
    )
