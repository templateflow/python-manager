"""Files generated from a template's metadata.

The same functions write the files (``tfmgr generate``) and check that the committed copies
are up to date (rules TF410, TF607 and TF801).

- ``tpl-<label>_atlases.tsv`` is written by people; each of its rows generates an
  ``atlas-<label>_description.json`` (BIDS 1.11).
- ``tpl-<label>_cohorts.tsv`` is generated from the ``cohort`` block of
  template_description.json.
- ``templates.tsv`` (root of the Archive) is generated from every template_description.json.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field

from .naming import parse
from .tables import NA, Table, dump_json, json_cell, write_tsv
from .tree import Tree, visible

#: atlases.tsv column -> atlas-<label>_description.json field (BIDS 1.11)
ATLAS_FIELDS = {
    'name': 'Name',
    'license': 'License',
    'description': 'Description',
    'authors': 'Authors',
    'curators': 'Curators',
    'funding': 'Funding',
    'references_and_links': 'ReferencesAndLinks',
    'species': 'Species',
    'sample_size': 'SampleSize',
    'derived_from': 'DerivedFrom',
    'level_type': 'LevelType',
    'rrid': 'RRID',
}
#: Columns of atlases.tsv: BIDS (bids-specification#2286), then TemplateFlow's
ATLAS_COLUMNS = {
    'atlas_id': 'required',
    'name': 'required',
    'license': 'required',
    'description': 'recommended',
    'authors': 'recommended',
    'curators': 'optional',
    'funding': 'optional',
    'references_and_links': 'recommended',
    'species': 'optional',
    'sample_size': 'optional',
    'derived_from': 'optional',
    'level_type': 'optional',
    'rrid': 'optional',
    'readme': 'recommended',
    'derived_from_atlas': 'optional',
}
#: Columns whose cells hold JSON arrays
ATLAS_ARRAYS = {'authors', 'curators', 'funding', 'references_and_links'}

COHORT_COLUMNS = [
    'cohort_id',
    'description',
    'age_min',
    'age_max',
    'age_units',
    'sample_size',
    'sex',
]
COHORT_SIDECAR = {
    'cohort_id': {'Description': 'Cohort identifier (cohort-<index> in file names).'},
    'description': {'Description': 'Readable name of the cohort.'},
    'age_min': {'Description': 'Lowest age of the cohort.'},
    'age_max': {'Description': 'Highest age of the cohort.'},
    'age_units': {
        'Description': 'Units of age_min and age_max.',
        'Levels': {
            'weeks': 'Weeks (gestational, for neonates)',
            'months': 'Months',
            'years': 'Years',
        },
    },
    'sample_size': {'Description': 'Number of participants averaged into the cohort.'},
    'sex': {'Description': 'Sex of the participants.'},
}

TEMPLATE_COLUMNS = ['template_id', 'description', 'species', 'license', 'cohorts', 'atlases']


def atlas_label(atlas_id: str) -> str:
    return atlas_id.removeprefix('atlas-')


def atlas_description(row: dict[str, str]) -> dict:
    """The atlas description (BIDS 1.11) generated from a row of atlases.tsv."""
    out = {}
    for column, key in ATLAS_FIELDS.items():
        value = row.get(column, NA)
        if value in ('', NA, None):
            continue
        if column in ATLAS_ARRAYS or column == 'species':
            value = json_cell(value)
        elif column == 'sample_size':
            try:
                value = int(value) if value.isdigit() else float(value)
            except ValueError:
                pass  # reported by TF604
        out[key] = value
    return out


def atlas_descriptions(table: Table) -> dict[str, str]:
    """``{path: content}`` of the atlas descriptions generated from atlases.tsv."""
    return {
        f'atlas-{atlas_label(row["atlas_id"])}_description.json': dump_json(atlas_description(row))
        for row in table.rows
        if row.get('atlas_id', NA) not in ('', NA)
    }


def _cohort_description(key: str, cohort: dict) -> str:
    if cohort.get('name'):
        return cohort['name']
    age = cohort.get('age') or []
    units = cohort.get('units', '')
    if len(age) == 2 and age[0] != age[1]:
        return f'Ages {_num(age[0])}-{_num(age[1])} {units}'.strip()
    if age:
        return f'Age {_num(age[0])} {units}'.strip()
    return f'Cohort {key}'


def _num(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


def cohorts_table(description: dict) -> tuple[str, str] | None:
    """``(tsv, json)`` of the cohorts table, or ``None`` when the template has no cohorts."""
    cohorts = description.get('cohort') or {}
    if not cohorts:
        return None
    rows = []
    for key in sorted(cohorts, key=lambda k: (int(k) if k.isdigit() else 1e9, k)):
        cohort = cohorts[key] or {}
        age = cohort.get('age') or [None, None]
        if len(age) == 1:
            age = [age[0], age[0]]
        rows.append(
            {
                'cohort_id': f'cohort-{key}',
                'description': _cohort_description(key, cohort),
                'age_min': _num(age[0]) if age[0] is not None else None,
                'age_max': _num(age[1]) if age[1] is not None else None,
                'age_units': cohort.get('units'),
                'sample_size': cohort.get('samplesize'),
                'sex': cohort.get('sex'),
            }
        )
    return write_tsv(COHORT_COLUMNS, rows), dump_json(COHORT_SIDECAR)


def templates_table(
    descriptions: dict[str, dict], atlases: dict[str, list[str]] | None = None
) -> str:
    """templates.tsv from ``{template label: template_description}``."""
    atlases = atlases or {}
    rows = []
    for label in sorted(descriptions, key=str.lower):
        desc = descriptions[label]
        species = desc.get('Species')
        rows.append(
            {
                'template_id': f'tpl-{label}',
                'description': desc.get('Name'),
                'species': species,
                'license': desc.get('License'),
                'cohorts': len(desc.get('cohort') or {}) or None,
                'atlases': sorted(atlases.get(label, [])) or None,
            }
        )
    return write_tsv(TEMPLATE_COLUMNS, rows)


@dataclass
class ArchiveIndex:
    """What the Archive-level files and checks need from the templates."""

    descriptions: dict[str, dict] = field(default_factory=dict)
    """template_description.json of each template, by label."""
    atlases: dict[str, list[str]] = field(default_factory=dict)
    """Atlas labels in each template's file names, in order of first appearance."""
    targets: list[tuple[str, str]] = field(default_factory=list)
    """``(tpl-<label>/path, value)`` of every ``from`` and ``to`` entity of a transform."""


def collect_archive(trees: Iterable[Tree]) -> ArchiveIndex:
    """Read the templates of the Archive (templates.tsv, TF801 and TF803).

    A template whose template_description.json is missing or not JSON is left out.
    """
    index = ArchiveIndex()
    for tree in trees:
        data = tree.read_bytes('template_description.json')
        if data is None:
            continue
        try:
            index.descriptions[tree.label] = json.loads(data)
        except ValueError:
            continue
        for path in visible(tree.files()):
            f = parse(path)
            if 'atlas' in f.entities:
                found = index.atlases.setdefault(tree.label, [])
                if f.entities['atlas'] not in found:
                    found.append(f.entities['atlas'])
            if f.suffix == 'xfm':
                for key in ('from', 'to'):
                    if key in f.entities:
                        index.targets.append((f'{tree.name}/{path}', f.entities[key]))
    return index
