"""Facts about the labels of segmentations (``tfmgr migrate labels``).

A lookup table describes the values of the segmentations it applies to: the migration
checks every converted table against the label values of its images, and rebuilds the
tables of surface atlases from the label tables their GIFTI files carry. Like the header
facts (:mod:`.headers`), these facts are read once, with nibabel, from a checkout where the
data are present, and kept in two tables:

* ``labels-<version>.tsv``: per file (``tpl-<label>/<path>``, md5), the label values
  (integer ranges such as ``0-5,34``), how far the stored values are from integers
  (``rounding``: scaled data read as near-integers), and the id of its GIFTI label table;
* ``labeltables-<version>.tsv``: the distinct GIFTI label tables (id, index, name, color).

Values of non-integer images (beyond :data:`TOLERANCE`) are not kept: no table can
describe them.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path

from ..naming import parse
from ..tables import NA, read_tsv, write_tsv
from .snapshot import Snapshot

COLUMNS = ['path', 'md5', 'values', 'rounding', 'table']
TABLE_COLUMNS = ['table', 'index', 'name', 'color']
#: Stored values this close to integers are label values (scaled integer data)
TOLERANCE = 0.05
#: Label facts of the Archive (TemplateFlow 2.0 migration), shipped with tfmanager
BUNDLED = ('labels-2.0.0.tsv', 'labeltables-2.0.0.tsv')
VOLUMES = ('.nii.gz', '.nii')


def ranges(values: Iterable[int]) -> str:
    """Integers as sorted ranges.

    >>> ranges([5, 0, 1, 2, 34, 3, 4, 36, 35, -1])
    '-1-5,34-36'
    >>> ranges([])
    ''
    """
    out: list[str] = []
    start = prev = None
    for v in sorted(set(values)):
        if start is not None and v == prev + 1:
            prev = v
            continue
        if start is not None:
            out.append(str(start) if start == prev else f'{start}-{prev}')
        start = prev = v
    if start is not None:
        out.append(str(start) if start == prev else f'{start}-{prev}')
    return ','.join(out)


def parse_ranges(text: str) -> frozenset[int]:
    """The integers of :func:`ranges`.

    >>> sorted(parse_ranges('-3--1,0,4-6'))
    [-3, -2, -1, 0, 4, 5, 6]
    """
    out: set[int] = set()
    for part in filter(None, text.split(',')):
        cut = part.find('-', 1)
        if cut < 0:
            out.add(int(part))
        else:
            out.update(range(int(part[:cut]), int(part[cut + 1 :]) + 1))
    return frozenset(out)


@dataclass(frozen=True)
class Labels:
    """The labels of a segmentation (a volume or a ``.label.gii`` file)."""

    path: str
    """``tpl-<label>/...``"""
    md5: str
    values: frozenset[int] | None
    """The label values in the data (``None``: the data are not integers)."""
    rounding: float = 0.0
    """The largest distance of a stored value to its integer."""
    table: str | None = None
    """Id of the GIFTI label table (:class:`LabelIndex` ``tables``)."""

    def row(self) -> dict:
        return {
            'path': self.path,
            'md5': self.md5,
            'values': NA if self.values is None else ranges(self.values),
            'rounding': NA if not self.rounding else f'{self.rounding:.3g}',
            'table': self.table,
        }


def needed(snapshot: Snapshot) -> list[str]:
    """The annexed segmentations of a template whose labels the migration needs.

    Volumes and ``.label.gii`` files named ``dseg`` (before the renames): the lookup
    tables that apply to them are checked against their values.
    """
    out = []
    for path, entry in snapshot.entries.items():
        f = parse(path)
        if not (entry.annexed and f.is_bids and f.suffix == 'dseg'):
            continue
        if f.extension in VOLUMES or f.extension == '.label.gii':
            out.append(path)
    return sorted(out)


def table_id(rows: list[tuple[int, str, str]]) -> str:
    """A short id of a label table (sha256 of its rows)."""
    text = '\n'.join(f'{i}\t{name}\t{color}' for i, name, color in rows)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _hex(rgba) -> str:
    return '#' + ''.join(f'{min(255, max(0, round(float(c) * 255))):02x}' for c in rgba[:3])


def read_labels(path: str | os.PathLike) -> tuple[dict, list[tuple[int, str, str]] | None]:
    """Label facts of a segmentation file (needs nibabel: ``tfmanager[content]``).

    Returns the fields of :class:`Labels` (values, rounding) and, for a GIFTI file, its
    label table as ``(index, name, color)`` rows.
    """
    import nibabel as nb
    import numpy as np

    try:
        img = nb.load(os.fspath(path))
    except Exception as exc:  # nibabel raises many types for unreadable files
        raise ValueError(f'{path}: {exc}') from exc
    table = None
    if isinstance(img, nb.gifti.GiftiImage):
        data = np.concatenate([np.ravel(d.data) for d in img.darrays]) if img.darrays else []
        table = sorted(
            (int(lab.key), (lab.label or '').strip(), _hex(lab.rgba))
            for lab in img.labeltable.labels
        )
    elif isinstance(img, nb.Nifti1Image):
        data = np.asanyarray(img.dataobj)
    else:
        raise ValueError(f'{path}: not NIfTI or GIFTI ({type(img).__name__}).')
    unique = np.unique(np.asarray(data, dtype='float64'))
    whole = np.rint(unique)
    rounding = float(np.max(np.abs(unique - whole))) if unique.size else 0.0
    values = None if rounding > TOLERANCE else frozenset(int(v) for v in whole)
    return {'values': values, 'rounding': rounding}, table


def dump(labels: Iterable[Labels], tables: Mapping[str, list]) -> tuple[str, str]:
    """The two tables of label facts (TSV, sorted)."""
    rows = sorted((lab.row() for lab in labels), key=lambda r: r['path'].encode())
    table_rows = [
        {'table': tid, 'index': i, 'name': name, 'color': color}
        for tid in sorted(tables)
        for i, name, color in tables[tid]
    ]
    return write_tsv(COLUMNS, rows), write_tsv(TABLE_COLUMNS, table_rows)


def load(text: str, tables_text: str) -> tuple[dict[str, Labels], dict[str, list]]:
    """``{path: Labels}`` and ``{table id: [(index, name, color)]}`` from the two tables."""
    out = {}
    for row in read_tsv(text).rows:
        out[row['path']] = Labels(
            path=row['path'],
            md5=row['md5'],
            values=None if row['values'] == NA else parse_ranges(row['values']),
            rounding=0.0 if row['rounding'] == NA else float(row['rounding']),
            table=None if row['table'] == NA else row['table'],
        )
    tables: dict[str, list] = {}
    for row in read_tsv(tables_text).rows:
        tables.setdefault(row['table'], []).append((int(row['index']), row['name'], row['color']))
    return out, tables


@cache
def _bundled() -> tuple[dict[str, Labels], dict[str, list]]:
    data = files('tfmanager.migrate').joinpath('data')
    return load(*(data.joinpath(name).read_text() for name in BUNDLED))


class LabelIndex:
    """Label facts by path, checked against the md5 of the file they describe."""

    def __init__(self, labels: Mapping[str, Labels], tables: Mapping[str, list] | None = None):
        self.labels = dict(labels)
        self.tables = dict(tables or {})

    @classmethod
    def bundled(cls) -> LabelIndex:
        """The facts shipped with tfmanager (the Archive before TemplateFlow 2.0)."""
        return cls(*_bundled())

    @classmethod
    def from_files(cls, labels: str | os.PathLike, tables: str | os.PathLike) -> LabelIndex:
        return cls(*load(Path(labels).read_text(), Path(tables).read_text()))

    def get(self, path: str, md5: str | None) -> tuple[Labels | None, str]:
        """The facts of ``tpl-<label>/...`` and their state: ``ok``, ``missing`` or ``stale``."""
        labels = self.labels.get(path)
        if labels is None:
            return None, 'missing'
        if md5 is not None and labels.md5 != md5:
            return None, 'stale'
        return labels, 'ok'
