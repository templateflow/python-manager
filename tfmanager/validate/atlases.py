"""TF6xx: atlases and their descriptions."""

from __future__ import annotations

import json
import re

from ..generate import (
    ATLAS_ARRAYS,
    ATLAS_COLUMNS,
    DESCRIPTION,
    atlas_descriptions,
    atlas_label,
)
from ..ruleset import load_ruleset
from ..tables import NA, Table, read_tsv
from .core import Context, check

PERSON = re.compile(load_ruleset().description_schema['$defs']['person']['pattern'])

ATLAS_ID = re.compile(r'^atlas-[0-9a-zA-Z+]+$')
#: The page of an atlas (figures and other files of docs/atlases/ are not pages)
PAGE = re.compile(r'^docs/atlases/[^/]+\.md$')
#: Fields of the atlas description that do not belong in a file's sidecar
ATLAS_LEVEL_FIELDS = (
    'Authors',
    'Curators',
    'Funding',
    'Identifier',
    'License',
    'ReferencesAndLinks',
    'RRID',
    'SampleSize',
    'Species',
    'LevelType',
    'DerivedFrom',
)


def _people(value: str) -> list[str]:
    try:
        people = json.loads(value) if value != NA else []
    except ValueError:
        return []
    return [p for p in people if isinstance(p, str)] if isinstance(people, list) else []


def atlas_table_path(ctx: Context) -> str:
    return f'{ctx.tree.name}_atlases.tsv'


def atlas_table(ctx: Context) -> Table | None:
    data = ctx.tree.read_bytes(atlas_table_path(ctx))
    return None if data is None else read_tsv(data)


def atlas_labels(ctx: Context) -> set[str]:
    return {f.entities['atlas'] for f in ctx.bids_files.values() if 'atlas' in f.entities}


@check('metadata')
def check_atlases(ctx: Context):
    """TF601-TF607, TF609: the atlases table, its rows, and the generated descriptions."""
    from .licenses import report_expression

    labels = atlas_labels(ctx)
    path = atlas_table_path(ctx)
    table = atlas_table(ctx)
    _check_pages(ctx, table)
    if table is None:
        if labels:
            ctx.report('TF601', path, f'Missing; atlases: {", ".join(sorted(labels))}.')
        _check_descriptions(ctx, None)
        return

    missing = [
        c for c, level in ATLAS_COLUMNS.items() if level == 'required' and c not in table.columns
    ]
    if missing:
        ctx.report('TF604', path, f'Missing columns {missing}.')
    if table.columns and table.columns[:2] != ['atlas_id', 'name']:
        ctx.report('TF604', path, 'The first columns must be atlas_id and name.')

    rows: dict[str, dict] = {}
    for n, row in enumerate(table.rows, start=2):
        atlas_id = row.get('atlas_id', NA)
        if not ATLAS_ID.match(atlas_id):
            ctx.report('TF604', path, f'row {n}: atlas_id {atlas_id!r} is not atlas-<label>.')
            continue
        if atlas_id in rows:
            ctx.report('TF604', path, f'row {n}: {atlas_id} repeated.')
        rows[atlas_id] = row
        for column in ATLAS_ARRAYS & set(table.columns):
            value = row.get(column, NA)
            if value == NA:
                continue
            try:
                parsed = json.loads(value)
            except ValueError:
                parsed = None
            if not isinstance(parsed, list) or not all(isinstance(v, str) for v in parsed):
                ctx.report('TF604', path, f'row {n}: {column} must be a JSON array of strings.')
        for column in ('authors', 'curators'):
            for person in _people(row.get(column, NA)):
                if not PERSON.match(person):
                    ctx.report('TF310', path, f'row {n}: {column} {person!r} is not "Family I".')
        sample = row.get('sample_size', NA)
        if sample != NA and not sample.isdigit():
            ctx.report('TF604', path, f'row {n}: sample_size {sample!r} is not an integer.')
        if row.get('license', NA) not in (NA, ''):
            report_expression(ctx, path, row['license'], code_invalid='TF605')
        readme = row.get('readme', NA)
        if readme != NA and (
            not readme.startswith('docs/atlases/') or not ctx.tree.exists(readme)
        ):
            ctx.report(
                'TF606', path, f'row {n}: readme {readme!r} does not exist in docs/atlases/.'
            )

    described = {atlas_label(a) for a in rows}
    for label in sorted(labels - described):
        ctx.report('TF602', path, f'atlas-{label} has no row.')
    for label in sorted(described - labels):
        ctx.report('TF603', path, f'atlas-{label} matches no file.')

    _check_descriptions(ctx, table)


def _check_pages(ctx: Context, table: Table | None):
    """TF609: pages of ``docs/atlases/`` that no row of the atlases table points to."""
    pointed = {row.get('readme', NA) for row in table.rows} if table is not None else set()
    for page in ctx.files:
        if PAGE.match(page) and page not in pointed:
            ctx.report('TF609', page, 'No row of the atlases table has it as its readme.')


def _check_descriptions(ctx: Context, table: Table | None):
    expected = atlas_descriptions(table) if table is not None else {}
    present = {p for p in ctx.files if DESCRIPTION.match(p)}
    for path, content in expected.items():
        if path not in present:
            ctx.report('TF607', path, 'Missing; generate it from the atlases table.')
            continue
        if ctx.json(path) != json.loads(content):
            ctx.report('TF607', path, 'Does not match the atlases table.')
    for path in sorted(present - set(expected)):
        ctx.report('TF607', path, 'No row of the atlases table generates it.')


@check('metadata')
def check_sidecar_fields(ctx: Context):
    """TF608: atlas-level fields in the sidecars of atlas files."""
    for path, f in ctx.bids_files.items():
        if f.extension != '.json' or 'atlas' not in f.entities:
            continue
        data = ctx.json(path)
        if not isinstance(data, dict):
            continue
        fields = [k for k in ATLAS_LEVEL_FIELDS if k in data]
        if fields:
            ctx.report('TF608', path, f'Atlas-level fields: {", ".join(fields)}.')
