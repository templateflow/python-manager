"""What a migration plan is computed from: the files of a template, without image data.

A :class:`Snapshot` holds, for each visible file of a template, its size and md5 (from the
annex key of annexed files), the content of the files stored in git, and the rows of the
template's ``.renames.tsv``. It is read from the skeleton zip of the Python client (v2,
whose manifest has the size and md5 of every file) or from a checkout (any commit).

Both give the same :meth:`Snapshot.fingerprint`, which ``tfmgr migrate apply`` compares
to the plan's: commits that only touch hidden files (``.github/``, ``.datalad/``) leave it
unchanged, and any change of a file's content changes it.
"""

from __future__ import annotations

import hashlib
import os
import zipfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from ..add import ANNEX_KEY
from ..io import run_git
from ..tree import GitTree, MappingTree, visible

#: Version of the fingerprint's recipe
FINGERPRINT = 'tfm1'
MANIFEST = '.templateflow/manifest.tsv'
RENAMES = 'renames.tsv'
FRAGMENT = '.renames.tsv'
NA = 'n/a'


@dataclass(frozen=True)
class Entry:
    """A visible file of a template."""

    size: int | None
    md5: str | None
    content: bytes | None = None
    """Content of a file stored in git; ``None`` for annexed files."""
    mode: str = '100644'

    @property
    def annexed(self) -> bool:
        return self.content is None


@dataclass(frozen=True)
class Snapshot:
    """The files of a template, and its renames table."""

    name: str
    entries: Mapping[str, Entry]
    rows: tuple[tuple[str, str], ...] = ()
    """Rows of ``.renames.tsv`` (``old_path``, ``new_path``), relative to the template."""
    origin: Mapping[str, str] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.name.removeprefix('tpl-')

    def tree(self) -> MappingTree:
        """The files, for the validator (annexed files have no content)."""
        return MappingTree(self.name, {p: e.content for p, e in self.entries.items()})

    def fingerprint(self) -> str:
        """``tfm1:<sha256>`` of the visible files (path, size, md5) and the renames rows."""
        digest = hashlib.sha256()
        for path in sorted(self.entries, key=str.encode):
            entry = self.entries[path]
            size = NA if entry.size is None else str(entry.size)
            digest.update(f'{path}\t{size}\t{entry.md5 or NA}\n'.encode())
        digest.update(b'--\n')
        for old, new in sorted(self.rows, key=lambda r: f'{r[0]}\t{r[1]}'.encode()):
            digest.update(f'{old}\t{new}\n'.encode())
        return f'{FINGERPRINT}:{digest.hexdigest()}'


def read_rows(text: str) -> tuple[tuple[str, str], ...]:
    """Rows of a renames table (the header is checked by TF112 and TF804)."""
    rows = []
    for line in text.splitlines()[1:]:
        cells = line.rstrip('\r').split('\t')
        if len(cells) == 2 and all(cells):
            rows.append((cells[0], cells[1]))
    return tuple(rows)


def _template_row(cell: str, prefix: str) -> str:
    return cell if cell in (NA, 'purge') else cell.removeprefix(prefix)


def load_v2_zip(path: str | os.PathLike) -> dict[str, Snapshot]:
    """Every template of a v2 skeleton zip, by name (``tpl-<label>``).

    A member holds a file's content when its md5 is the manifest's; annexed files are
    empty stubs in the zip.
    """
    with zipfile.ZipFile(path) as archive:
        manifest = archive.read(MANIFEST).decode().splitlines()
        if manifest[:1] != ['path\tsize\tmd5']:
            raise ValueError(f'{path}: {MANIFEST} has an unknown header.')
        root_rows = (
            read_rows(archive.read(RENAMES).decode()) if RENAMES in archive.namelist() else ()
        )
        entries: dict[str, dict[str, Entry]] = {}
        for line in manifest[1:]:
            member, size, md5 = line.split('\t')
            name, _, rel = member.partition('/')
            data = archive.read(member)
            content = data if hashlib.md5(data).hexdigest() == md5 else None
            entries.setdefault(name, {})[rel] = Entry(
                size=None if size == NA else int(size),
                md5=None if md5 == NA else md5,
                content=content,
            )
    md5 = _file_md5(path)
    snapshots = {}
    for name, files in sorted(entries.items()):
        prefix = f'{name}/'
        rows = tuple(
            (old.removeprefix(prefix), _template_row(new, prefix))
            for old, new in root_rows
            if old.startswith(prefix)
        )
        snapshots[name] = Snapshot(
            name=name, entries=files, rows=rows, origin={'kind': 'v2-zip', 'md5': md5}
        )
    return snapshots


def load_checkout(
    root: str | os.PathLike, ref: str = 'HEAD', env: Mapping[str, str] | None = None
) -> Snapshot:
    """A template from a commit of its repository (the checkout itself is not read).

    ``env`` is passed to git (e.g. a temporary object store, for commits not kept).
    """
    tree = GitTree(root, ref, env=env)
    entries = {}
    for path in visible(tree.files()):
        mode = tree.mode(path)
        if mode == '120000':
            key = ANNEX_KEY.match(PurePosixPath(tree.link_target(path) or '').name)
            entries[path] = Entry(
                size=int(key['size']) if key else None,
                md5=key['md5'] if key else None,
                mode=mode,
            )
            continue
        data = tree.read_bytes(path)
        if data is not None and data.startswith(b'/annex/objects/'):
            # Unlocked annexed file: its pointer names the key
            key = ANNEX_KEY.match(PurePosixPath(data.decode(errors='replace').strip()).name)
            entries[path] = Entry(
                size=int(key['size']) if key else None,
                md5=key['md5'] if key else None,
                mode=mode,
            )
            continue
        entries[path] = Entry(
            size=None if data is None else len(data),
            md5=None if data is None else hashlib.md5(data).hexdigest(),
            content=data,
            mode=mode,
        )
    fragment = tree.read_text(FRAGMENT)
    commit = run_git(tree.repo, 'rev-parse', f'{ref}^{{commit}}', env=env).decode().strip()
    return Snapshot(
        name=tree.name,
        entries=entries,
        rows=read_rows(fragment) if fragment else (),
        origin={'kind': 'checkout', 'commit': commit},
    )


def load_source(
    path: str | os.PathLike, names: Iterable[str] | None = None
) -> dict[str, Snapshot]:
    """Templates by name, from a v2 skeleton zip, a template checkout (``tpl-<label>``), or
    an Archive checkout (its installed templates). ``names`` picks some (all by default)."""
    path = Path(path)
    wanted = None if names is None else list(names)
    if path.is_file():
        found = load_v2_zip(path)
    elif path.resolve().name.startswith('tpl-'):
        found = {path.resolve().name: path}
    else:
        found = {
            p.name: p
            for p in sorted(path.iterdir())
            if p.name.startswith('tpl-') and (p / '.git').exists()
        }
    missing = sorted(set(wanted or ()) - set(found))
    if missing:
        raise ValueError(f'{path}: no {", ".join(missing)} (or not installed).')
    out = {}
    for name in wanted if wanted is not None else sorted(found):
        item = found[name]
        out[name] = item if isinstance(item, Snapshot) else load_checkout(item)
    return out


def _file_md5(path: str | os.PathLike) -> str:
    digest = hashlib.md5()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()
