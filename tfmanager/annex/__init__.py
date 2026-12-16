"""Where annexed content lives, and how to get it, read with git and HTTPS alone.

Untrusted repositories (submissions, pull requests from forks) are inspected without running
git-annex, DataLad or any special remote:

- :mod:`.remote` reads a ``git-annex`` branch as data (the remotes of ``remote.log``, the
  URLs of ``<key>.log.web``), with a hardened git, and says where GIN serves a key;
- :mod:`.fetch` checks that a URL serves a key (:func:`head`) and downloads it
  (:func:`download`), over HTTPS to public addresses only, verified against the key's size
  and checksum.

Both modules use the Python standard library only.
"""

from .fetch import FetchError, Presence, download, head, key_checksum
from .remote import (
    GIN,
    TEMPLATEFLOW_GIN,
    AnnexInfo,
    Key,
    gin_object_url,
    key_from_target,
    parse_key,
    parse_remote_log,
    parse_web_log,
    read_annex_branch,
)

__all__ = [
    'GIN',
    'TEMPLATEFLOW_GIN',
    'AnnexInfo',
    'FetchError',
    'Key',
    'Presence',
    'download',
    'gin_object_url',
    'head',
    'key_checksum',
    'key_from_target',
    'parse_key',
    'parse_remote_log',
    'parse_web_log',
    'read_annex_branch',
]
