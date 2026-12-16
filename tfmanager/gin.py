"""GIN (https://gin.g-node.org): the repository that stores a template's data.

git-annex uploads to GIN over SSH only; anyone downloads from it over HTTPS. A token
(https://gin.g-node.org/user/settings/applications) is needed only to create the
repository.

>>> https_url('jane', 'tpl-X')
'https://gin.g-node.org/jane/tpl-X'
>>> ssh_url('jane', 'tpl-X')
'git@gin.g-node.org:/jane/tpl-X.git'

A dataset records the contributor's GIN as its common data source ``gin-<login>`` (their
GitHub login): ``gin-src`` is TemplateFlow's GIN, once the template is in the Archive.
tfmanager 26.0 named the contributor's ``gin-src``:

>>> log = sources('''
... 1f2e autoenable=true location=https://gin.g-node.org/jane/tpl-X name=gin-src type=git
... 3c4d name=other type=web timestamp=1s''')
>>> log
{'gin-src': 'https://gin.g-node.org/jane/tpl-X'}
>>> contributor_source(log, 'jane', 'tpl-X')
('gin-src', 'https://gin.g-node.org/jane/tpl-X')
>>> contributor_source({'gin-jane': 'https://gin.g-node.org/jane/tpl-X'}, 'jane', 'tpl-X')
('gin-jane', 'https://gin.g-node.org/jane/tpl-X')
>>> contributor_source({'gin-src': f'{GIN_URL}/templateflow/tpl-X'}, 'jane', 'tpl-X') is None
True
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from . import errors

GIN_URL = 'https://gin.g-node.org'
GIN_SSH = 'git@gin.g-node.org:'
TOKENS = 'https://gin.g-node.org/user/settings/applications'
#: The common data source of a template of the Archive: TemplateFlow's GIN
TEMPLATEFLOW_SOURCE = 'gin-src'


def https_url(user: str, name: str) -> str:
    return f'{GIN_URL}/{user}/{name}'


def ssh_url(user: str, name: str) -> str:
    return f'{GIN_SSH}/{user}/{name}.git'


def split_url(url: str) -> tuple[str, str]:
    """``(user, name)`` of a repository's HTTPS URL."""
    user, name = url.rstrip('/').rsplit('/', 2)[-2:]
    return user, name


def source_name(login: str) -> str:
    """The name of a contributor's GIN as a dataset's common data source."""
    return f'gin-{login}'


def sources(remote_log: str) -> dict[str, str]:
    """``{name: location}`` of the git remotes recorded in a ``remote.log`` of git-annex."""
    found = {}
    for line in remote_log.splitlines():
        fields = dict(f.split('=', 1) for f in line.split()[1:] if '=' in f)
        location = fields.get('location', '')
        if fields.get('type') == 'git' and location.startswith('http') and 'name' in fields:
            found[fields['name']] = location
    return found


def contributor_source(
    recorded: dict[str, str], login: str, template: str
) -> tuple[str, str] | None:
    """``(name, location)`` of the contributor's GIN repository of ``template``, if recorded.

    ``gin-<login>``, or a ``gin-src`` that tfmanager 26.0 recorded (not TemplateFlow's).
    """
    for name in (source_name(login), TEMPLATEFLOW_SOURCE):
        url = recorded.get(name, '')
        if url.startswith(f'{GIN_URL}/') and url.rstrip('/').endswith(f'/{template}'):
            if not url.startswith(f'{GIN_URL}/templateflow/'):
                return name, url
    return None


def _request(method: str, url: str, headers: dict, data: bytes | None = None):
    """``(status, body)``; network failures raise :class:`OSError`."""
    request = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


@dataclass
class Gin:
    """GIN's API (``http`` is replaced in tests)."""

    token: str | None = None
    http: Callable = _request

    def _call(self, method: str, path: str, payload: dict | None = None, auth: bool = True):
        headers = {'Accept': 'application/json'}
        if auth:
            if not self.token:
                raise errors.EnvironmentProblem(
                    'A GIN token is needed to create the GIN repository.',
                    f'Create one at {TOKENS}, and give it with --gin-token or GIN_TOKEN.',
                )
            headers['Authorization'] = f'token {self.token}'
        data = None
        if payload is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(payload).encode()
        try:
            status, body = self.http(method, f'{GIN_URL}/api/v1/{path}', headers, data)
        except OSError as exc:
            raise errors.RemoteError(f'GIN could not be reached: {exc}') from exc
        if auth and status in (401, 403):
            raise errors.EnvironmentProblem('GIN refused the token.', f'Create one at {TOKENS}.')
        if status >= 500:
            raise errors.RemoteError(f'GIN answered {status} to {method} {path}.')
        return status, body

    def user(self) -> str:
        """The login of the token's owner."""
        status, body = self._call('GET', 'user')
        try:
            user = json.loads(body)
            return user.get('login') or user['username']
        except (ValueError, KeyError, AttributeError) as exc:
            raise errors.RemoteError(f'GIN gave an unexpected answer ({status}).') from exc

    def exists(self, user: str, name: str) -> bool:
        """Whether the public repository ``user/name`` exists (asked anonymously)."""
        status, _ = self._call('GET', f'repos/{user}/{name}', auth=False)
        return status == 200

    def create(self, name: str, description: str) -> None:
        """Create a public repository of the token's owner (one that exists is fine)."""
        payload = {'name': name, 'description': description[:255], 'private': False}
        status, body = self._call('POST', 'user/repos', payload)
        if status not in (200, 201, 409, 422):
            raise errors.RemoteError(
                f'GIN did not create {name} ({status}): {body.decode(errors="replace")[:200]}'
            )


def unserved(url: str, keys: Iterable[str], head: Callable | None = None) -> dict[str, str]:
    """``{key: reason}`` of the annex keys the GIN repository at ``url`` does not serve.

    Each key is asked for anonymously, with one HTTP ``HEAD``
    (:func:`tfmanager.annex.head`).
    """
    from .annex import gin_object_url
    from .annex import head as _head

    head = head or _head
    missing = {}
    for key in keys:
        found = head(gin_object_url(url, key), key)
        if not found:
            missing[key] = getattr(found, 'reason', '') or 'not served'
    return missing


def unreachable(reason: str) -> bool:
    """Whether :func:`unserved` gave this reason because GIN could not be asked.

    GIN answers ``404`` (no repository, or a private one) or ``500`` (no such key):

    >>> unreachable('HTTP 500 from gin.g-node.org')
    False
    >>> unreachable('12 bytes, the annex key says 10')
    False
    >>> unreachable('gin.g-node.org: [Errno -3] Temporary failure in name resolution')
    True
    """
    return not (reason.startswith('HTTP ') or 'the annex key says' in reason)
