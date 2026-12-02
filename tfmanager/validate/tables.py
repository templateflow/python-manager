"""TF4xx: lookup tables and other TSV files."""

from __future__ import annotations

import re

from ..generate import cohorts_table
from ..naming import FileName
from ..tables import NA, Table, read_tsv
from .core import Context, check

LOOKUP_COLUMNS = ('index', 'name', 'abbreviation', 'color', 'mapping')
COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')
INTEGER = re.compile(r'^[0-9]+$')


def _ancestors(dirname: str) -> list[str]:
    parts = dirname.split('/') if dirname else []
    return ['/'.join(parts[:i]) for i in range(len(parts), -1, -1)]


def applicable(ctx: Context, f: FileName, suffix: str, extension: str) -> list[FileName]:
    """Files with ``suffix`` and ``extension`` that apply to ``f`` by inheritance.

    The closest (deepest directory, most entities) come first.
    """
    found = []
    for directory in _ancestors(f.dirname):
        candidates = [
            g
            for g in ctx.bids_files.values()
            if g.dirname == directory
            and g.suffix == suffix
            and g.extension == extension
            and all(f.entities.get(k) == v for k, v in g.entities.items())
        ]
        found += sorted(candidates, key=lambda g: -len(g.entities))
    return found


def lookup_for(ctx: Context, f: FileName) -> FileName | None:
    """The lookup table of a segmentation, if any."""
    tables = applicable(ctx, f, f.suffix, '.tsv')
    return tables[0] if tables else None


def read(ctx: Context, path: str) -> Table | None:
    data = ctx.tree.read_bytes(path)
    return None if data is None else read_tsv(data)


@check('metadata')
def check_tsv_format(ctx: Context):
    """TF406: every TSV file is well formed."""
    for path in ctx.files:
        if not path.endswith('.tsv') or ctx.tree.is_annexed(path):
            continue
        table = read(ctx, path)
        if table is not None and table.problems:
            shown = '; '.join(table.problems[:3]) + ('; ...' if len(table.problems) > 3 else '')
            ctx.report('TF406', path, shown)


@check('metadata')
def check_lookups_present(ctx: Context):
    """TF401, TF407: segmentations have a lookup table."""
    for path, f in ctx.bids_files.items():
        if f.extension not in ('.nii.gz', '.nii') or f.suffix not in ('dseg', 'probseg'):
            continue
        if f.suffix == 'probseg' and 'label' in f.entities:
            continue  # one class per file, named by its label entity
        if lookup_for(ctx, f) is not None:
            continue
        if f.suffix == 'dseg':
            ctx.report('TF401', path, 'No dseg.tsv applies.')
        else:
            ctx.report(
                'TF407',
                path,
                'No probseg.tsv applies (one class per file goes in label-<class>).',
            )


def _column_descriptions(ctx: Context, f: FileName) -> set[str]:
    described = set()
    for sidecar in applicable(ctx, f, f.suffix, '.json'):
        data = ctx.json(sidecar.path)
        if isinstance(data, dict):
            described |= {k for k, v in data.items() if isinstance(v, dict)}
    return described


@check('metadata')
def check_lookup_columns(ctx: Context):
    """TF402-TF405, TF408: columns and values of lookup tables."""
    for path, f in ctx.bids_files.items():
        if f.extension != '.tsv' or f.suffix not in ('dseg', 'probseg'):
            continue
        table = read(ctx, path)
        if table is None or not table.columns:
            continue
        missing = [c for c in ('index', 'name') if c not in table.columns]
        if missing:
            ctx.report('TF402', path, f'Columns {table.columns}; missing {missing}.')
        extra = [c for c in table.columns if c not in LOOKUP_COLUMNS]
        if extra and not missing:
            undescribed = [c for c in extra if c not in _column_descriptions(ctx, f)]
            if undescribed:
                ctx.report('TF408', path, f'Undescribed columns {undescribed}.')

        if 'index' in table.columns:
            values = table.column('index')
            bad = [v for v in values if not INTEGER.match(v)]
            if bad:
                ctx.report('TF403', path, f'Non-integer indices: {bad[:5]}.')
            dupes = sorted({v for v in values if values.count(v) > 1})
            if dupes:
                ctx.report('TF403', path, f'Repeated indices: {dupes[:5]}.')
        if 'color' in table.columns:
            bad = [v for v in table.column('color') if v != NA and not COLOR.match(v)]
            if bad:
                ctx.report('TF404', path, f'Colors {bad[:3]}.')
        if 'mapping' in table.columns:
            bad = [v for v in table.column('mapping') if v != NA and not INTEGER.match(v)]
            if bad:
                ctx.report('TF405', path, f'Mappings {bad[:3]}.')


@check('metadata')
def check_cohorts_table(ctx: Context):
    """TF410: the cohorts table is generated from template_description.json."""
    desc = ctx.description
    if desc is None or not isinstance(desc.get('cohort'), dict):
        return
    try:
        expected = cohorts_table(desc)
    except (TypeError, ValueError, AttributeError):
        return  # the description is malformed (TF301)
    if expected is None:
        return
    paths = (f'{ctx.tree.name}_cohorts.tsv', f'{ctx.tree.name}_cohorts.json')
    for path, content in zip(paths, expected, strict=True):
        current = ctx.tree.read_text(path)
        if current is None:
            ctx.report('TF410', path, 'Missing.')
        elif current != content:
            ctx.report('TF410', path, 'Out of date.')
