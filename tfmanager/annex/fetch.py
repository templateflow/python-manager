"""Check and download annexed content from URLs that untrusted datasets register, safely.

Requests:

- use https only, to public addresses (the host is resolved first and the connection is
  pinned to the checked address, so the cloud metadata endpoint, loopback and private
  networks are unreachable, also through redirects or DNS rebinding);
- follow at most ``MAX_REDIRECTS`` redirects, each checked the same way.

:func:`download` stops at the size recorded in the annex key, and keeps the file only if it
matches the key's checksum. :func:`head` checks that a URL serves a key without downloading
it: the size the server reports must be the key's.
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import os
import re
import socket
import ssl
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from .remote import parse_key

#: Sent with every request; programs that reuse this module may set their own
USER_AGENT = 'tfmanager (+https://github.com/templateflow/python-manager)'
MAX_REDIRECTS = 5
#: Give up on one download after this long (seconds), however slowly data keep coming
DEADLINE = 30 * 60
_HASHES = {
    'MD5': ('md5', 32),
    'SHA1': ('sha1', 40),
    'SHA224': ('sha224', 56),
    'SHA256': ('sha256', 64),
    'SHA384': ('sha384', 96),
    'SHA512': ('sha512', 128),
}
_REDIRECTS = (301, 302, 303, 307, 308)


class FetchError(Exception):
    """A file could not be downloaded (the message says why)."""


class _Transient(FetchError):
    """A server error or rate limit: worth one more try after a pause."""


#: Seconds to wait before each retry after a server error, a rate limit or a network error
RETRY_DELAYS = (10, 30, 90)
#: After this many failures in a row, a host is skipped for the rest of the run
GIVE_UP_AFTER = 8
_STREAK: dict[str, int] = {}


def reset_hosts() -> None:
    """Forget the hosts given up on (e.g. between runs, or in tests)."""
    _STREAK.clear()


def key_checksum(key: str) -> tuple[str, str, int | None] | None:
    """``(hash algorithm, digest, size)`` from an annex key, None without a checksum.

    >>> key_checksum('MD5E-s5364658--c1676a2e98bbc5c506b0189b9b162728.nii.gz')
    ('md5', 'c1676a2e98bbc5c506b0189b9b162728', 5364658)
    >>> key_checksum('WORM-s10-m1700000000--file.nii.gz') is None
    True
    """
    parsed = parse_key(key)
    if parsed is None:
        return None
    backend = parsed.backend
    extension = backend.endswith('E') and backend[:-1] in _HASHES
    base = backend[:-1] if extension else backend
    if base not in _HASHES:
        return None
    algo, length = _HASHES[base]
    digest = parsed.name.split('.', 1)[0] if extension else parsed.name
    if not re.fullmatch(f'[0-9a-f]{{{length}}}', digest):
        return None
    return algo, digest, parsed.size


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split('%', 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def public_address(host: str, port: int = 443) -> str:
    """One address of ``host``; every address it resolves to must be public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        raise FetchError(f'{host} does not resolve') from error
    addresses = sorted({info[4][0] for info in infos}, key=lambda a: ':' in a)
    if not addresses or not all(_public(a) for a in addresses):
        raise FetchError(f'{host} is not a public host')
    return addresses[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS to a pre-checked address, verifying the certificate of ``host``."""

    def __init__(self, host: str, address: str, timeout: float):
        self._tf_context = ssl.create_default_context()
        super().__init__(host, 443, timeout=timeout, context=self._tf_context)
        self._tf_address = address

    def connect(self) -> None:
        sock = socket.create_connection((self._tf_address, 443), self.timeout)
        self.sock = self._tf_context.wrap_socket(sock, server_hostname=self.host)


def _target(url: str) -> urllib.parse.SplitResult:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname:
        raise FetchError(f'not an https URL: {url[:200]}')
    if parts.username or parts.password or (parts.port not in (None, 443)):
        raise FetchError(f'unsupported URL: {url[:200]}')
    return parts


def _request(url: str, method: str, timeout: float):
    """``(connection, response, url)`` of the first answer that is not a redirect.

    The caller closes the connection.
    """
    for _ in range(MAX_REDIRECTS + 1):
        parts = _target(url)
        address = public_address(parts.hostname)
        conn = _PinnedHTTPSConnection(parts.hostname, address, timeout)
        try:
            target = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
            conn.request(
                method, target, headers={'User-Agent': USER_AGENT, 'Accept-Encoding': 'identity'}
            )
            response = conn.getresponse()
        except BaseException:
            conn.close()
            raise
        if response.status not in _REDIRECTS:
            return conn, response, url
        conn.close()
        location = response.getheader('Location')
        if not location:
            raise FetchError(f'redirect without a location from {parts.hostname}')
        url = urllib.parse.urljoin(url, location)
    raise FetchError('too many redirects')


def _download_one(
    url: str, dest: Path, algo: str, digest: str, size: int | None, limit: int, timeout: float
) -> None:
    conn, response, url = _request(url, 'GET', timeout)
    host = urllib.parse.urlsplit(url).hostname
    try:
        if response.status == 429 or response.status >= 500:
            raise _Transient(f'HTTP {response.status} from {host}')
        if response.status != 200:
            raise FetchError(f'HTTP {response.status} from {host}')
        hasher = hashlib.new(algo)
        received = 0
        started = time.monotonic()
        partial = dest.with_name(dest.name + '.part')
        with open(partial, 'wb') as out:
            while chunk := response.read(1 << 20):
                received += len(chunk)
                if received > limit:
                    raise FetchError(f'larger than expected ({limit} bytes)')
                if time.monotonic() - started > DEADLINE:
                    raise FetchError('download too slow')
                hasher.update(chunk)
                out.write(chunk)
        if size is not None and received != size:
            partial.unlink(missing_ok=True)
            raise FetchError(f'got {received} bytes, the annex key says {size}')
        if hasher.hexdigest() != digest:
            partial.unlink(missing_ok=True)
            raise FetchError('checksum mismatch: the file differs from the dataset')
        os.replace(partial, dest)
    finally:
        conn.close()


def download(
    urls: list[str],
    key: str,
    dest: Path,
    max_bytes: int,
    timeout: float = 60,
    guesses: frozenset[str] = frozenset(),
) -> str:
    """Download the content of ``key`` into ``dest`` from the first URL that works.

    ``guesses`` are URLs tried on the off chance (e.g. the conventional GIN location):
    their failures are not reported. Returns the URL used; raises ``FetchError`` (with
    every other URL's reason) otherwise.
    """
    checksum = key_checksum(key)
    if checksum is None:
        raise FetchError('its annex key has no checksum to verify the download against')
    algo, digest, size = checksum
    if size is not None and size > max_bytes:
        raise FetchError(f'too large to preview ({size / 1e9:.1f} GB)')
    if not urls:
        raise FetchError('no public URL is registered for it')
    dest.parent.mkdir(parents=True, exist_ok=True)
    reasons = []
    for url in urls:
        before = len(reasons)
        host = urllib.parse.urlsplit(url).hostname or ''
        if _STREAK.get(host, 0) >= GIVE_UP_AFTER:
            reasons.append(f'{host} kept failing: skipped in this run')
            continue
        for attempt in range(len(RETRY_DELAYS) + 1):
            try:
                _download_one(url, dest, algo, digest, size, size or max_bytes, timeout)
                _STREAK[host] = 0
                return url
            except _Transient as error:
                reason = str(error)
            except FetchError as error:
                reasons.append(str(error))
                break
            except (OSError, http.client.HTTPException) as error:
                reason = f'{host}: {error}'
            # A server error, rate limit or network failure: wait and retry, unless the host
            # keeps failing (then the run moves on, and the next run retries)
            _STREAK[host] = _STREAK.get(host, 0) + 1
            if attempt == len(RETRY_DELAYS) or _STREAK[host] >= GIVE_UP_AFTER:
                reasons.append(reason)
                break
            time.sleep(RETRY_DELAYS[attempt])
        dest.with_name(dest.name + '.part').unlink(missing_ok=True)
        if url in guesses:
            del reasons[before:]
    if not reasons:
        raise FetchError('no public URL is registered for it')
    raise FetchError('; '.join(dict.fromkeys(reasons)))


@dataclass(frozen=True)
class Presence:
    """What :func:`head` found: true when the URL serves the key.

    >>> bool(Presence('https://gin.g-node.org/x', False, 'HTTP 404 from gin.g-node.org'))
    False
    """

    url: str
    """The URL asked (redirects are followed, and not recorded)."""
    present: bool
    reason: str = ''
    """Why the key is not there (empty when it is)."""
    size: int | None = None
    """The size the server reported (``Content-Length``), if any."""

    def __bool__(self) -> bool:
        return self.present


def head(url: str, key: str, timeout: float = 30) -> Presence:
    """Whether ``url`` serves the content of ``key``, asked with one HTTP ``HEAD``.

    The rules of :func:`download` apply (https, public addresses, checked redirects).
    The answer must be ``200``, and the size the server reports, when it reports one, must
    be the key's. Nothing is retried, and nothing raises: a failure is a :class:`Presence`
    that is false, whose ``reason`` says why. GIN answers ``500`` for a key it does not
    hold, and ``404`` when the repository does not exist (or is private).
    """
    parsed = parse_key(key)
    expected = parsed.size if parsed else None
    try:
        conn, response, final = _request(url, 'HEAD', timeout)
    except FetchError as error:
        return Presence(url, False, str(error))
    except (OSError, http.client.HTTPException) as error:
        host = urllib.parse.urlsplit(url).hostname or ''
        return Presence(url, False, f'{host}: {error}')
    try:
        host = urllib.parse.urlsplit(final).hostname
        if response.status != 200:
            return Presence(url, False, f'HTTP {response.status} from {host}')
        length = (response.getheader('Content-Length') or '').strip()
        size = int(length) if length.isdigit() else None
        if expected is not None and size is not None and size != expected:
            return Presence(url, False, f'{size} bytes, the annex key says {expected}', size)
        return Presence(url, True, size=size)
    finally:
        conn.close()
