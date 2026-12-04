"""Facts from image headers that a migration plan needs (``tfmgr migrate headers``).

Some decisions of a migration depend on image headers: the ``res`` of a volume whose name
has none, or of a template without ``res`` blocks (the grid: zooms, shape, origin); the
volumes of a 4D probabilistic segmentation (the rows of its ``probseg.tsv``); and whether
a GIFTI file is a mesh or data on one (its intent and number of arrays). These facts are
read once, with nibabel, from a checkout where the image data are present (``datalad get``
of the files :func:`needed` lists), and kept in a table keyed by each file's md5. Plans
are then computed without image data, and a file whose content changed has a stale row.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from ..naming import parse
from ..ruleset import load_ruleset
from ..tables import NA, read_tsv, write_tsv
from .snapshot import Snapshot

COLUMNS = ['path', 'md5', 'format', 'shape', 'zooms', 'origin', 'dtype', 'intent', 'arrays']
GIFTI = ('.gii',)
#: Header facts of the Archive (TemplateFlow 2.0 migration), shipped with tfmanager
BUNDLED = 'headers-2.0.0.tsv'


@dataclass(frozen=True)
class Header:
    """Facts from the header of an image (NIfTI) or a GIFTI file."""

    path: str
    """``tpl-<label>/...``"""
    md5: str
    format: str
    """``nifti1``, ``nifti2`` or ``gifti``."""
    shape: tuple[int, ...]
    """All dimensions (NIfTI), or those of the first data array (GIFTI)."""
    zooms: tuple[float, ...] | None = None
    origin: tuple[float, ...] | None = None
    dtype: str | None = None
    intent: str | None = None
    """NIfTI intent name, or the GIFTI intent of the first data array."""
    arrays: int | None = None
    """Number of GIFTI data arrays."""

    @property
    def volumes(self) -> int:
        """Volumes of a NIfTI image (1 unless 4D)."""
        return self.shape[3] if self.format != 'gifti' and len(self.shape) > 3 else 1

    def grid(self) -> dict | None:
        """The grid as a ``res`` block describes it (NIfTI)."""
        if self.zooms is None or self.origin is None:
            return None
        return {
            'zooms': list(self.zooms),
            'shape': list(self.shape[:3]),
            'origin': list(self.origin),
        }

    def row(self) -> dict:
        return {
            'path': self.path,
            'md5': self.md5,
            'format': self.format,
            'shape': list(self.shape),
            'zooms': None if self.zooms is None else list(self.zooms),
            'origin': None if self.origin is None else list(self.origin),
            'dtype': self.dtype,
            'intent': self.intent,
            'arrays': self.arrays,
        }


def needed(snapshot: Snapshot) -> list[str]:
    """The annexed files of a template whose header facts the migration needs.

    - volumes (``.nii.gz`` or ``.nii``) without ``res``, or with a ``res`` that is not an
      index (``iso4mm``);
    - every volume of a template without ``res`` blocks (they are built from headers);
    - probabilistic segmentations without ``label`` (maybe 4D: the rows of probseg.tsv);
    - GIFTI files without a suffix, or whose suffix does not allow their extension
      (mesh or data: the rule set decides from the header).
    """
    rs = load_ruleset()
    entry = snapshot.entries.get('template_description.json')
    try:
        description = json.loads(entry.content) if entry and entry.content else {}
    except ValueError:
        description = {}
    blocks = description.get('res') if isinstance(description, dict) else None
    out = []
    for path, entry in snapshot.entries.items():
        if not entry.annexed:
            continue
        f = parse(path)
        if not f.is_bids:
            continue
        if f.extension in ('.nii.gz', '.nii'):
            res = f.entities.get('res')
            if (
                res is None
                or not res.isdigit()
                or not blocks
                or (f.suffix == 'probseg' and 'label' not in f.entities)
            ):
                out.append(path)
        elif f.extension.endswith(GIFTI):
            allowed = rs.suffixes.get(f.suffix, {}).get('extensions', ())
            if f.suffix is None or f.extension not in allowed:
                out.append(path)
    return sorted(out)


def read_header(path: str | os.PathLike) -> dict:
    """Header facts of an image file (needs nibabel: ``tfmanager[content]``).

    nibabel tells formats apart by the file name: give the path in the template (an
    annexed file's link), not the annex object.
    """
    import nibabel as nb

    from ..images import grid

    try:
        img = nb.load(os.fspath(path))
    except Exception as exc:  # nibabel raises many types for unreadable files
        raise ValueError(f'{path}: {exc}') from exc
    if isinstance(img, nb.gifti.GiftiImage):
        first = img.darrays[0] if img.darrays else None
        return {
            'format': 'gifti',
            'shape': tuple(int(d) for d in first.dims) if first is not None else (),
            'dtype': str(first.data.dtype) if first is not None else None,
            'intent': (
                nb.nifti1.intent_codes.niistring[first.intent] if first is not None else None
            ),
            'arrays': len(img.darrays),
        }
    if not isinstance(img, nb.Nifti1Image):
        raise ValueError(f'{path}: not NIfTI or GIFTI ({type(img).__name__}).')
    g = grid(img)
    return {
        'format': 'nifti2' if isinstance(img, nb.Nifti2Image) else 'nifti1',
        'shape': tuple(int(n) for n in img.shape),
        'zooms': tuple(g['zooms']),
        'origin': tuple(g['origin']),
        'dtype': str(img.get_data_dtype()),
        'intent': img.header.get_intent()[0],
    }


def dump(headers: Iterable[Header]) -> str:
    """The table of header facts (TSV, sorted by path)."""
    rows = sorted((h.row() for h in headers), key=lambda r: r['path'].encode())
    return write_tsv(COLUMNS, rows)


def _cell(value: str):
    return None if value == NA else json.loads(value)


def load(text: str) -> dict[str, Header]:
    """``{path: Header}`` from the table."""
    out = {}
    for row in read_tsv(text).rows:
        shape, zooms, origin = (_cell(row[c]) for c in ('shape', 'zooms', 'origin'))
        out[row['path']] = Header(
            path=row['path'],
            md5=row['md5'],
            format=row['format'],
            shape=tuple(shape),
            zooms=None if zooms is None else tuple(zooms),
            origin=None if origin is None else tuple(origin),
            dtype=None if row['dtype'] == NA else row['dtype'],
            intent=None if row['intent'] == NA else row['intent'],
            arrays=None if row['arrays'] == NA else int(row['arrays']),
        )
    return out


class HeaderIndex:
    """Header facts by path, checked against the md5 of the file they describe."""

    def __init__(self, headers: Mapping[str, Header]):
        self.headers = dict(headers)

    @classmethod
    def bundled(cls) -> HeaderIndex:
        """The facts shipped with tfmanager (the Archive before TemplateFlow 2.0)."""
        return cls(load(files('tfmanager.migrate').joinpath('data', BUNDLED).read_text()))

    @classmethod
    def from_file(cls, path: str | os.PathLike) -> HeaderIndex:
        return cls(load(Path(path).read_text()))

    def get(self, path: str, md5: str | None) -> tuple[Header | None, str]:
        """The facts of ``tpl-<label>/...`` and their state: ``ok``, ``missing`` or ``stale``."""
        header = self.headers.get(path)
        if header is None:
            return None, 'missing'
        if md5 is not None and header.md5 != md5:
            return None, 'stale'
        return header, 'ok'
