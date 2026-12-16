"""Read a git-annex branch as data: the remotes of a dataset, and the URLs of its keys.

No git-annex, DataLad or special remote runs here, and git runs hardened (no hooks, no
local or ``ext::`` transports, no submodules, no LFS), so that repositories under review
can be read safely:

- ``remote.log`` describes the special remotes. GIN repositories are git remotes
  published as a common data source (``datalad siblings configure --as-common-datasrc``:
  ``type=git``, ``location=https://gin.g-node.org/<owner>/<repo>``); legacy submissions
  name an OSF node.
- ``<key>.log.web`` lists the URLs registered for a key (``git annex addurl``).

GIN serves the content of a key over HTTPS at :func:`gin_object_url`.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

#: GIN, where TemplateFlow and contributors keep annexed content
GIN = 'https://gin.g-node.org'
#: TemplateFlow's organization on GIN (``<TEMPLATEFLOW_GIN>/tpl-<label>``)
TEMPLATEFLOW_GIN = f'{GIN}/templateflow'
#: A GIN repository, as ``remote.log`` records it
GIN_REPO = re.compile(r'^https://gin\.g-node\.org/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
#: Largest file of the git-annex branch read (logs are a few hundred bytes)
MAX_LOG_BYTES = 1024 * 1024

_GIT_CONFIG = [
    # Never run anything the repository could configure, never fetch from local paths
    '-c',
    'core.hooksPath=/dev/null',
    '-c',
    'protocol.file.allow=never',
    '-c',
    'protocol.ext.allow=never',
    '-c',
    'submodule.recurse=false',
    # git-lfs, if installed, must not download anything
    '-c',
    'filter.lfs.smudge=',
    '-c',
    'filter.lfs.process=',
    '-c',
    'filter.lfs.required=false',
]
_OSF_NODE = re.compile(r'^[a-z0-9]{5,10}$')
_KEY = re.compile(
    r'^(?P<backend>[A-Z0-9]+)(?:-s(?P<size>[0-9]+))?(?:-[a-zA-Z][0-9]+)*--(?P<name>[^/]+)$'
)


def git_bytes(*args: str, cwd: str | os.PathLike | None = None, input: bytes | None = None):  # noqa: A002
    """Run a hardened ``git`` and return its standard output (bytes).

    The environment is rebuilt (``PATH`` and ``HOME`` only), the system configuration is
    ignored, prompts are off, and the configuration of ``_GIT_CONFIG`` is forced.
    Raises :class:`subprocess.CalledProcessError` when git fails.
    """
    env = {
        'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
        'HOME': os.environ.get('HOME', '/tmp'),  # noqa: S108
        'GIT_TERMINAL_PROMPT': '0',
        'GIT_LFS_SKIP_SMUDGE': '1',
        'GIT_CONFIG_NOSYSTEM': '1',
    }
    return subprocess.run(  # noqa: S603
        ['git', *_GIT_CONFIG, *args],  # noqa: S607
        cwd=cwd,
        env=env,
        input=input,
        check=True,
        capture_output=True,
        timeout=600,
    ).stdout


def git(*args: str, cwd: str | os.PathLike | None = None) -> str:
    """:func:`git_bytes`, decoded."""
    return git_bytes(*args, cwd=cwd).decode('utf-8', errors='replace')


@dataclass(frozen=True)
class Key:
    """The parts of a git-annex key (``MD5E-s5364658--c167...28.nii.gz``)."""

    backend: str
    size: int | None
    name: str
    """What follows ``--``: the checksum (and extension, for ``*E`` backends)."""


def parse_key(key: str) -> Key | None:
    """The parts of a git-annex key, ``None`` if ``key`` is not one.

    >>> parse_key('MD5E-s5364658--c1676a2e98bbc5c506b0189b9b162728.nii.gz')
    Key(backend='MD5E', size=5364658, name='c1676a2e98bbc5c506b0189b9b162728.nii.gz')
    >>> parse_key('SHA256E-s10-m1700000000--ab.txt').size
    10
    >>> parse_key('not/a--key') is None
    True
    """
    match = _KEY.match(key)
    if not match:
        return None
    size = match['size']
    return Key(match['backend'], int(size) if size else None, match['name'])


def key_from_target(target: str | bytes | None) -> str | None:
    """The key of an annexed file, from its symbolic link target or its pointer file.

    >>> key_from_target('../.git/annex/objects/Xx/Yy/MD5E-s1--x.nii.gz/MD5E-s1--x.nii.gz')
    'MD5E-s1--x.nii.gz'
    >>> key_from_target(b'/annex/objects/MD5E-s1--x.nii.gz\\n')
    'MD5E-s1--x.nii.gz'
    >>> key_from_target('tpl-X_T1w.nii.gz') is None
    True
    """
    if target is None:
        return None
    if isinstance(target, bytes):
        target = target.decode('utf-8', errors='replace')
    target = target.strip()
    if '/annex/objects/' not in f'/{target}':
        return None
    key = target.rsplit('/', 1)[-1]
    return key if parse_key(key) else None


@dataclass
class AnnexInfo:
    """What a git-annex branch says about a dataset."""

    urls: dict[str, list[str]] = field(default_factory=dict)
    """Key -> the https URLs registered for it."""
    osf_nodes: list[str] = field(default_factory=list)
    gin_repos: list[str] = field(default_factory=list)
    """GIN repositories recorded as remotes (``https://gin.g-node.org/<owner>/<repo>``)."""


def parse_web_log(text: str) -> list[str]:
    """URLs currently registered in a ``<key>.log.web`` (the latest state of each wins).

    >>> parse_web_log('1700000000s 1 https://a.org/x\\n1700000001s 0 https://a.org/x\\n'
    ...               '1700000002s 1 https://b.org/y\\n')
    ['https://b.org/y']
    """
    state: dict[str, tuple[float, bool]] = {}
    for line in text.splitlines():
        parts = line.split(None, 2)
        if len(parts) != 3 or not parts[0].endswith('s'):
            continue
        try:
            stamp = float(parts[0][:-1])
        except ValueError:
            continue
        url = parts[2].strip()
        if url not in state or state[url][0] <= stamp:
            state[url] = (stamp, parts[1] == '1')
    return [url for url, (_, present) in state.items() if present]


def parse_remote_log(text: str) -> tuple[list[str], list[str]]:
    """``(OSF nodes, GIN repositories)`` of the remotes described in ``remote.log``.

    GIN repositories are git remotes published as a common data source
    (``datalad siblings configure --as-common-datasrc``).

    >>> parse_remote_log('b4ba autoenable=true externaltype=osf name=osf-storage '
    ...                  'node=grxq5 type=external timestamp=1779969956s\\n'
    ...                  'f333 autoenable=true location=https://gin.g-node.org/someone/tpl-X '
    ...                  'name=gin-src type=git timestamp=1711458903s\\n')
    (['grxq5'], ['https://gin.g-node.org/someone/tpl-X'])
    """
    latest: dict[str, tuple[float, dict[str, str]]] = {}
    for line in text.splitlines():
        uuid, _, rest = line.partition(' ')
        fields = dict(item.split('=', 1) for item in rest.split() if '=' in item)
        try:
            stamp = float(fields.get('timestamp', '0s').rstrip('s'))
        except ValueError:
            stamp = 0.0
        if uuid not in latest or latest[uuid][0] <= stamp:
            latest[uuid] = (stamp, fields)
    remotes = [f for _, f in latest.values()]
    osf = [
        f['node']
        for f in remotes
        if f.get('type') == 'external'
        and f.get('externaltype') == 'osf'
        and _OSF_NODE.match(f.get('node', ''))
    ]
    gin = [
        f['location'].rstrip('/').removesuffix('.git')
        for f in remotes
        if f.get('type') == 'git' and GIN_REPO.match(f.get('location', '').rstrip('/'))
    ]
    return osf, list(dict.fromkeys(gin))


def gin_object_url(repo: str, key: str) -> str:
    """Where a GIN repository serves the content of ``key`` (git-annex's hashdirlower layout).

    >>> url = gin_object_url('https://gin.g-node.org/templateflow/tpl-X',
    ...                      'MD5E-s1763084--04e6e6eae189c060ba17478e097c6a24.nii.gz')
    >>> url.split('/annex/')[1][:16]
    'objects/665/b98/'
    """
    digest = hashlib.md5(key.encode()).hexdigest()  # noqa: S324 (git-annex's layout, not security)
    return f'{repo}/annex/objects/{digest[:3]}/{digest[3:6]}/{key}/{key}'


def read_annex_branch(repo: str | os.PathLike, ref: str = 'git-annex') -> AnnexInfo:
    """What the git-annex branch ``ref`` of ``repo`` records (empty if there is none).

    ``ref`` is any tree-ish: the local ``git-annex`` branch, or the branch fetched from a
    clone (``refs/remotes/origin/git-annex``). Only https URLs are kept, and files larger
    than ``MAX_LOG_BYTES`` are skipped.
    """
    if ref.startswith('-'):
        raise ValueError(f'not a git reference: {ref}')
    info = AnnexInfo()
    try:
        listing = git_bytes('ls-tree', '-r', '-z', '-l', ref, '--', cwd=Path(repo))
    except subprocess.CalledProcessError:
        return info
    wanted: dict[str, list[str]] = {}  # blob sha -> names (logs can be identical)
    for record in listing.split(b'\0'):
        meta, _, name = record.partition(b'\t')
        parts = meta.split()
        if len(parts) != 4 or parts[1] != b'blob' or not parts[3].isdigit():
            continue
        path = name.decode('utf-8', errors='replace')
        base = path.rsplit('/', 1)[-1]
        small = int(parts[3]) <= MAX_LOG_BYTES
        if small and (path == 'remote.log' or base.endswith('.log.web')):
            wanted.setdefault(parts[2].decode(), []).append(path)
    if not wanted:
        return info
    out = git_bytes(
        'cat-file', '--batch', cwd=Path(repo), input=''.join(f'{s}\n' for s in wanted).encode()
    )
    pos = 0
    while pos < len(out):
        eol = out.index(b'\n', pos)
        header = out[pos:eol].split()
        start = eol + 1
        if len(header) != 3:  # '<sha> missing'
            pos = start
            continue
        size = int(header[2])
        text = out[start : start + size].decode('utf-8', errors='replace')
        pos = start + size + 1
        for name in wanted.get(header[0].decode(), []):
            if name == 'remote.log':
                info.osf_nodes, info.gin_repos = parse_remote_log(text)
                continue
            key = name.rsplit('/', 1)[-1][: -len('.log.web')]
            urls = [u for u in parse_web_log(text) if u.startswith('https://')]
            if urls and parse_key(key):
                info.urls[key] = urls
    return info
