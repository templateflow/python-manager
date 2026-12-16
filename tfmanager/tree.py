"""Read-only views of a template's files.

The validator never needs image content to check names and metadata, so templates can be
read from a DataLad dataset without annexed content, from the skeleton zip that ships with the
Python client, or from an in-memory mapping (tests, migration plans).

Directory trees never follow symbolic links: a git-annex symlink is reported as an annexed
file, and any other symlink is ignored. This keeps untrusted clones (e.g. submissions
under review) from making the validator read files outside the template.
"""

from __future__ import annotations

import os
import stat
import zipfile
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path, PurePosixPath

from .io import run_git

#: Largest text file the validator reads (bytes)
MAX_TEXT_BYTES = 8 * 1024 * 1024
#: Most bytes of file content a GitTree keeps (it reads small files ahead of use)
MAX_CACHE_BYTES = 32 * 1024 * 1024
#: Largest symbolic link target, or git-annex pointer file, read from git (bytes)
MAX_LINK_BYTES = 4096


class Tree:
    """Interface of a template's file tree.

    Paths are relative to the template directory and use POSIX separators.
    """

    name: str
    """Name of the template directory (``tpl-<label>``)."""

    def files(self) -> Iterator[str]:
        """All files, including annexed files whose content is absent."""
        raise NotImplementedError

    def is_annexed(self, path: str) -> bool:
        """Whether the file is managed by git-annex (or an empty stub in a skeleton)."""
        raise NotImplementedError

    def read_bytes(self, path: str) -> bytes | None:
        """Content of a file tracked in git, or ``None`` (annexed, missing or too large)."""
        raise NotImplementedError

    def local_path(self, path: str) -> Path | None:
        """A local path whose content can be opened (image checks), if any."""
        return None

    def read_text(self, path: str) -> str | None:
        data = self.read_bytes(path)
        if data is None:
            return None
        return data.decode('utf-8', errors='replace')

    def exists(self, path: str) -> bool:
        return path in set(self.files())

    @property
    def label(self) -> str:
        return self.name.removeprefix('tpl-')


def _is_hidden(path: str) -> bool:
    return any(part.startswith('.') for part in PurePosixPath(path).parts)


def _annex_target(target: str) -> bool:
    return '/annex/objects/' in f'/{target}' or target.startswith('.git/annex/objects/')


class DirectoryTree(Tree):
    """A template directory on disk (a DataLad dataset, or plain files).

    Parameters
    ----------
    root
        The template directory (``.../tpl-<label>``).
    trusted
        Allow opening annexed content (resolving git-annex symlinks) for image checks.
        Leave ``False`` for untrusted data.

    """

    def __init__(self, root: str | os.PathLike, trusted: bool = False):
        self.root = Path(root)
        self.name = self.root.name
        self.trusted = trusted
        self._files: dict[str, str] | None = None

    def _scan(self) -> dict[str, str]:
        if self._files is not None:
            return self._files
        found: dict[str, str] = {}
        stack = ['']
        while stack:
            rel = stack.pop()
            with os.scandir(self.root / rel if rel else self.root) as it:
                for entry in it:
                    relpath = f'{rel}/{entry.name}' if rel else entry.name
                    if entry.name == '.git' and not rel:
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(relpath)
                    elif stat.S_ISREG(st.st_mode):
                        found[relpath] = 'file'
                    elif stat.S_ISLNK(st.st_mode):
                        target = os.readlink(entry.path)
                        if _annex_target(target):
                            found[relpath] = 'annex'
        self._files = dict(sorted(found.items()))
        return self._files

    def files(self) -> Iterator[str]:
        yield from self._scan()

    def exists(self, path: str) -> bool:
        return path in self._scan()

    def is_annexed(self, path: str) -> bool:
        kind = self._scan().get(path)
        if kind == 'annex':
            return True
        if kind == 'file':
            # Unlocked annexed files (pointer files) in adjusted branches
            try:
                with open(self.root / path, 'rb') as fh:
                    head = fh.read(256)
            except OSError:
                return False
            return head.startswith(b'/annex/objects/')
        return False

    def read_bytes(self, path: str) -> bytes | None:
        if self._scan().get(path) != 'file':
            return None
        full = self.root / path
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
        try:
            fd = os.open(full, flags)
        except OSError:
            return None
        with os.fdopen(fd, 'rb') as fh:
            data = fh.read(MAX_TEXT_BYTES + 1)
        if len(data) > MAX_TEXT_BYTES:
            return None
        return data

    def local_path(self, path: str) -> Path | None:
        kind = self._scan().get(path)
        if kind == 'file':
            # An unlocked annexed file whose content is absent is a pointer, not data
            return None if self.is_annexed(path) else self.root / path
        if kind == 'annex' and self.trusted:
            target = (self.root / path).resolve()
            return target if target.is_file() else None
        return None


class GitTree(Tree):
    """A template as recorded in a git commit (or any tree-ish), read without a checkout.

    The same rules as :class:`DirectoryTree` apply: a symbolic link counts only if it
    points into the annex (an annexed file), other symbolic links and submodules are left
    out, and annexed content is never read. This checks a commit before it is checked out
    (``tfmgr migrate apply``) or one that never is (a pull request's head).

    Memory is bounded: the smallest files are read ahead, together, up to
    ``MAX_CACHE_BYTES`` (validation reads most of them), and any other file is read when
    asked and not kept.

    Parameters
    ----------
    repo
        The template's git repository (``.../tpl-<label>``).
    treeish
        A commit, branch or tree of that repository.
    name
        The template directory name, if not that of ``repo``.

    """

    def __init__(
        self,
        repo: str | os.PathLike,
        treeish: str = 'HEAD',
        name: str | None = None,
        env: Mapping[str, str] | None = None,
    ):
        self.repo = Path(repo)
        self.treeish = treeish
        self.name = name or self.repo.resolve().name
        self.env = dict(env) if env else None
        """Extra environment of git (e.g. a temporary object store)."""
        self._files: dict[str, tuple[str, str, int]] | None = None
        self._links: dict[str, str] = {}
        self._blobs: dict[str, bytes] = {}
        self._cached = 0

    def _cat(self, shas: Iterable[str]) -> dict[str, bytes]:
        """Read blobs with one ``git cat-file --batch``."""
        wanted = sorted(set(shas))
        if not wanted:
            return {}
        out = run_git(
            self.repo,
            'cat-file',
            '--batch',
            input=''.join(f'{s}\n' for s in wanted).encode(),
            env=self.env,
        )
        blobs = {}
        pos = 0
        while pos < len(out):
            eol = out.index(b'\n', pos)
            sha, _, size = out[pos:eol].split()
            start = eol + 1
            blobs[sha.decode()] = out[start : start + int(size)]
            pos = start + int(size) + 1
        return blobs

    def _scan(self) -> dict[str, tuple[str, str, int]]:
        """``{path: (mode, blob sha, size)}`` of the files that count."""
        if self._files is not None:
            return self._files
        listing = run_git(
            self.repo, 'ls-tree', '-r', '-z', '-l', '--full-tree', self.treeish, env=self.env
        )
        entries = {}
        for record in listing.split(b'\0'):
            if not record:
                continue
            meta, _, path = record.partition(b'\t')
            mode, kind, sha, size = meta.split()
            if kind == b'blob':
                entries[path.decode('utf-8', 'surrogateescape')] = (
                    mode.decode(),
                    sha.decode(),
                    int(size),
                )
        # Annex links are ~140 bytes: longer link targets are not annexed files
        links = self._cat(
            sha
            for mode, sha, size in entries.values()
            if mode == '120000' and size <= MAX_LINK_BYTES
        )
        self._links = {sha: data.decode(errors='replace') for sha, data in links.items()}

        def counts(entry: tuple[str, str, int]) -> bool:
            mode, sha, _ = entry
            return mode != '120000' or _annex_target(self._links.get(sha, ''))

        self._files = {path: entry for path, entry in sorted(entries.items()) if counts(entry)}
        return self._files

    def files(self) -> Iterator[str]:
        yield from self._scan()

    def exists(self, path: str) -> bool:
        return path in self._scan()

    def mode(self, path: str) -> str | None:
        """The git mode of a file (``100644``, ``100755``, or ``120000`` for annex links)."""
        entry = self._scan().get(path)
        return None if entry is None else entry[0]

    def entry(self, path: str) -> tuple[str, str, int] | None:
        """``(mode, blob sha, size)`` of a file as git records it, ``None`` if absent."""
        return self._scan().get(path)

    def link_target(self, path: str) -> str | None:
        """Where an annexed file's symbolic link points (its annex key is the last part)."""
        entry = self._scan().get(path)
        if entry is None or entry[0] != '120000':
            return None
        return self._links.get(entry[1])

    def is_annexed(self, path: str) -> bool:
        entry = self._scan().get(path)
        if entry is None:
            return False
        if entry[0] == '120000':
            return True
        # Unlocked annexed files (pointer files) in adjusted branches
        return entry[2] <= MAX_LINK_BYTES and (self.read_bytes(path) or b'').startswith(
            b'/annex/objects/'
        )

    def read_bytes(self, path: str) -> bytes | None:
        entry = self._scan().get(path)
        if entry is None or entry[0] == '120000' or entry[2] > MAX_TEXT_BYTES:
            return None
        _, sha, size = entry
        if sha not in self._blobs:
            self._read_ahead(sha, size)
        if sha in self._blobs:
            return self._blobs[sha]
        return self._cat([sha])[sha]  # Over the budget: read, and not kept

    def _read_ahead(self, sha: str, size: int) -> None:
        """Keep a blob and, in the same ``git`` call, the smallest blobs not read yet, as
        long as all fit in what is left of ``MAX_CACHE_BYTES``."""
        budget = MAX_CACHE_BYTES - self._cached
        if size > budget:
            return
        others = sorted(
            {
                (n, other)
                for mode, other, n in self._scan().values()
                if mode != '120000'
                and n <= MAX_TEXT_BYTES
                and other != sha
                and other not in self._blobs
            }
        )
        batch, total = [sha], size
        for n, other in others:
            if total + n > budget:
                break
            batch.append(other)
            total += n
        self._blobs.update(self._cat(batch))
        self._cached += total


class ZipTree(Tree):
    """A template inside a skeleton zip (empty members are annexed stubs)."""

    def __init__(self, archive: zipfile.ZipFile, name: str):
        self.archive = archive
        self.name = name
        prefix = f'{name}/'
        self._members = {
            info.filename[len(prefix) :]: info
            for info in archive.infolist()
            if info.filename.startswith(prefix) and not info.is_dir()
        }

    @classmethod
    def templates(cls, path: str | os.PathLike) -> list[ZipTree]:
        archive = zipfile.ZipFile(path)
        names = sorted(
            {n.split('/', 1)[0] for n in archive.namelist() if n.startswith('tpl-') and '/' in n}
        )
        return [cls(archive, name) for name in names]

    def files(self) -> Iterator[str]:
        yield from sorted(self._members)

    def exists(self, path: str) -> bool:
        return path in self._members

    def is_annexed(self, path: str) -> bool:
        info = self._members.get(path)
        return (
            info is not None
            and info.file_size == 0
            and not path.endswith(('.json', '.tsv', '.md', '.txt'))
        )

    def read_bytes(self, path: str) -> bytes | None:
        info = self._members.get(path)
        if info is None or info.file_size > MAX_TEXT_BYTES:
            return None
        return self.archive.read(info)


class MappingTree(Tree):
    """An in-memory tree: ``{path: bytes or str}``; ``None`` marks an annexed file."""

    def __init__(self, name: str, files: Mapping[str, bytes | str | None]):
        self.name = name
        self._files = {
            path: (data.encode() if isinstance(data, str) else data)
            for path, data in sorted(files.items())
        }

    def files(self) -> Iterator[str]:
        yield from self._files

    def exists(self, path: str) -> bool:
        return path in self._files

    def is_annexed(self, path: str) -> bool:
        return path in self._files and self._files[path] is None

    def read_bytes(self, path: str) -> bytes | None:
        return self._files.get(path)


def visible(paths: Iterable[str]) -> list[str]:
    """Paths without hidden components (``.git*``, ``.datalad/``, ``.renames.tsv``...)."""
    return [p for p in paths if not _is_hidden(p)]
