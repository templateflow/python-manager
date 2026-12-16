"""The safe downloader and presence check: public https hosts only, checked redirects,
verified content."""

from __future__ import annotations

import hashlib
import socket

import pytest

from tfmanager.annex import fetch
from tfmanager.annex.fetch import FetchError, download, head, public_address

CONTENT = b'nifti bytes' * 100
MD5 = hashlib.md5(CONTENT).hexdigest()  # noqa: S324
KEY = f'MD5E-s{len(CONTENT)}--{MD5}.nii.gz'


@pytest.fixture(autouse=True)
def _fresh_hosts():
    """Each test starts without hosts given up on."""
    fetch.reset_hosts()
    yield
    fetch.reset_hosts()


@pytest.fixture
def dns(monkeypatch):
    """Resolve names from a table instead of the network."""
    table = {
        'good.example.org': ['93.184.216.34'],
        'internal.example.org': ['10.0.0.5'],
        'meta.example.org': ['169.254.169.254'],
        'mixed.example.org': ['93.184.216.34', '127.0.0.1'],
        'mapped.example.org': ['::ffff:127.0.0.1'],
    }

    def getaddrinfo(host, port, type=0):  # noqa: A002
        if host not in table:
            raise socket.gaierror('unknown')
        return [(None, None, None, '', (addr, port)) for addr in table[host]]

    monkeypatch.setattr(socket, 'getaddrinfo', getaddrinfo)
    return table


@pytest.mark.parametrize(
    'host', ['internal.example.org', 'meta.example.org', 'mixed.example.org', 'mapped.example.org']
)
def test_non_public_hosts_are_refused(dns, host):
    with pytest.raises(FetchError, match='not a public host'):
        public_address(host)


def test_public_hosts_are_allowed(dns):
    assert public_address('good.example.org') == '93.184.216.34'


@pytest.mark.parametrize(
    'url',
    [
        'http://good.example.org/file.nii.gz',
        'ftp://good.example.org/file.nii.gz',
        'https://user:pass@good.example.org/file.nii.gz',
        'https://good.example.org:8080/file.nii.gz',
        'file:///etc/passwd',
    ],
)
def test_unsupported_urls(url):
    with pytest.raises(FetchError):
        fetch._target(url)


class FakeResponse:
    def __init__(self, status, body=b'', location=None, headers=None):
        self.status = status
        self._body = body
        self._headers = dict(headers or {})
        if location:
            self._headers['Location'] = location

    def getheader(self, name):
        return self._headers.get(name)

    def read(self, n):
        chunk, self._body = self._body[:n], self._body[n:]
        return chunk


@pytest.fixture
def server(monkeypatch, dns):
    """Canned responses by (host, path); records the addresses and methods of requests."""
    routes = {}
    connected = []

    class FakeConnection:
        def __init__(self, host, address, timeout):
            self.host = host
            connected.append(address)

        def request(self, method, target, headers):
            self.target = target
            self.method = method
            assert headers['User-Agent'] == fetch.USER_AGENT

        def getresponse(self):
            answer = routes[(self.method, self.host, self.target)]
            return answer.pop(0) if isinstance(answer, list) else answer

        def close(self):
            pass

    monkeypatch.setattr(fetch, '_PinnedHTTPSConnection', FakeConnection)
    return routes, connected


def test_download_verifies_and_follows_public_redirects(server, tmp_path):
    routes, connected = server
    routes[('GET', 'good.example.org', '/a')] = FakeResponse(302, location='/b')
    routes[('GET', 'good.example.org', '/b')] = FakeResponse(200, CONTENT)
    dest = tmp_path / 'out.nii.gz'
    assert (
        download(['https://good.example.org/a'], KEY, dest, 10**6) == 'https://good.example.org/a'
    )
    assert dest.read_bytes() == CONTENT
    assert connected == ['93.184.216.34', '93.184.216.34']


def test_redirects_to_internal_addresses_are_refused(server, tmp_path):
    routes, _ = server
    routes[('GET', 'good.example.org', '/a')] = FakeResponse(
        302, location='https://meta.example.org/latest/meta-data'
    )
    with pytest.raises(FetchError, match='not a public host'):
        download(['https://good.example.org/a'], KEY, tmp_path / 'x.nii.gz', 10**6)
    assert not (tmp_path / 'x.nii.gz').exists()


def test_redirects_are_capped(server, tmp_path):
    routes, connected = server
    routes[('GET', 'good.example.org', '/a')] = FakeResponse(302, location='/a')
    with pytest.raises(FetchError, match='too many redirects'):
        download(['https://good.example.org/a'], KEY, tmp_path / 'x.nii.gz', 10**6)
    assert len(connected) == fetch.MAX_REDIRECTS + 1


def test_checksum_mismatch(server, tmp_path):
    routes, _ = server
    routes[('GET', 'good.example.org', '/a')] = FakeResponse(200, b'X' * len(CONTENT))
    with pytest.raises(FetchError, match='checksum mismatch'):
        download(['https://good.example.org/a'], KEY, tmp_path / 'x.nii.gz', 10**6)
    assert not list(tmp_path.iterdir())


def test_oversized_responses_are_cut(server, tmp_path):
    routes, _ = server
    routes[('GET', 'good.example.org', '/a')] = FakeResponse(200, CONTENT + b'more')
    with pytest.raises(FetchError, match='larger than expected'):
        download(['https://good.example.org/a'], KEY, tmp_path / 'x.nii.gz', 10**6)


def test_falls_back_to_the_next_url(server, tmp_path):
    routes, _ = server
    routes[('GET', 'good.example.org', '/gone')] = FakeResponse(404)
    routes[('GET', 'good.example.org', '/ok')] = FakeResponse(200, CONTENT)
    urls = ['https://good.example.org/gone', 'https://good.example.org/ok']
    assert download(urls, KEY, tmp_path / 'x.nii.gz', 10**6).endswith('/ok')


def test_keys_without_checksum_or_urls(tmp_path):
    with pytest.raises(FetchError, match='no checksum'):
        download(['https://good.example.org/a'], 'WORM-s10-m1--x.nii.gz', tmp_path / 'x', 10**6)
    with pytest.raises(FetchError, match='no public URL'):
        download([], KEY, tmp_path / 'x', 10**6)
    with pytest.raises(FetchError, match='too large'):
        download(['https://good.example.org/a'], KEY, tmp_path / 'x', 10)


def test_server_errors_are_retried(server, tmp_path, monkeypatch):
    routes, connected = server
    monkeypatch.setattr(fetch, 'RETRY_DELAYS', (0, 0, 0))
    routes[('GET', 'good.example.org', '/a')] = [
        FakeResponse(500),
        FakeResponse(502),
        FakeResponse(429),
        FakeResponse(200, CONTENT),
    ]
    assert download(['https://good.example.org/a'], KEY, tmp_path / 'x.nii.gz', 10**6)
    assert len(connected) == 4


def test_failing_hosts_are_given_up_for_the_run(server, tmp_path, monkeypatch):
    routes, connected = server
    monkeypatch.setattr(fetch, 'RETRY_DELAYS', (0, 0, 0))
    monkeypatch.setattr(fetch, 'GIVE_UP_AFTER', 3)
    routes[('GET', 'good.example.org', '/a')] = [FakeResponse(500) for _ in range(10)]
    with pytest.raises(FetchError, match='HTTP 500'):
        download(['https://good.example.org/a'], KEY, tmp_path / 'x', 10**6)
    assert len(connected) == 3  # three failures in a row: the host is given up
    with pytest.raises(FetchError, match='kept failing: skipped in this run'):
        download(['https://good.example.org/a'], KEY, tmp_path / 'x', 10**6)
    assert len(connected) == 3  # not contacted again


def test_failed_guesses_are_not_reported(server, tmp_path):
    routes, _ = server
    routes[('GET', 'good.example.org', '/guess')] = FakeResponse(404)
    routes[('GET', 'good.example.org', '/gone')] = FakeResponse(410)
    guess = 'https://good.example.org/guess'
    with pytest.raises(FetchError, match='^no public URL is registered for it$'):
        download([guess], KEY, tmp_path / 'x', 10**6, guesses=frozenset({guess}))
    with pytest.raises(FetchError, match='^HTTP 410 from good.example.org$'):
        download(
            [guess, 'https://good.example.org/gone'],
            KEY,
            tmp_path / 'x',
            10**6,
            guesses=frozenset({guess}),
        )


def test_head_finds_the_key(server):
    routes, connected = server
    routes[('HEAD', 'good.example.org', '/a')] = FakeResponse(302, location='/b')
    routes[('HEAD', 'good.example.org', '/b')] = FakeResponse(
        200, headers={'Content-Length': str(len(CONTENT))}
    )
    found = head('https://good.example.org/a', KEY)
    assert found
    assert (found.url, found.size, found.reason) == ('https://good.example.org/a', 1100, '')
    assert len(connected) == 2


def test_head_without_a_size_trusts_the_status(server):
    routes, _ = server
    routes[('HEAD', 'good.example.org', '/a')] = FakeResponse(200)
    assert head('https://good.example.org/a', KEY).present


@pytest.mark.parametrize(
    ('response', 'reason'),
    [
        (FakeResponse(404), 'HTTP 404 from good.example.org'),
        (FakeResponse(500), 'HTTP 500 from good.example.org'),  # GIN, without the key
        (FakeResponse(200, headers={'Content-Length': '12'}), '12 bytes, the annex key says 1100'),
        (FakeResponse(302), 'redirect without a location'),
        (FakeResponse(302, location='http://good.example.org/b'), 'not an https URL'),
        (FakeResponse(302, location='https://internal.example.org/b'), 'not a public host'),
    ],
)
def test_head_reports_why_the_key_is_absent(server, response, reason):
    routes, _ = server
    routes[('HEAD', 'good.example.org', '/a')] = response
    found = head('https://good.example.org/a', KEY)
    assert not found
    assert reason in found.reason


def test_head_never_raises(dns, monkeypatch):
    assert 'not an https URL' in head('http://good.example.org/a', KEY).reason
    assert 'does not resolve' in head('https://nowhere.example.org/a', KEY).reason

    class Unreachable:
        def __init__(self, host, address, timeout):
            self.host = host

        def request(self, method, target, headers):
            raise ConnectionRefusedError('refused')

        def close(self):
            pass

    monkeypatch.setattr(fetch, '_PinnedHTTPSConnection', Unreachable)
    found = head('https://good.example.org/a', KEY)
    assert not found
    assert found.reason == 'good.example.org: refused'
