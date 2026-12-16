"""Files generated from a template's metadata.

The same functions write the files (``tfmgr generate``) and check that the committed copies
are up to date (rules TF410, TF607 and TF801).

- ``tpl-<label>_atlases.tsv`` is written by people; each of its rows generates an
  ``atlas-<label>_description.json`` (BIDS 1.11).
- ``tpl-<label>_cohorts.tsv`` is generated from the ``cohort`` block of
  template_description.json.
- ``templates.tsv`` (root of the Archive) is generated from every template_description.json.
- ``dataset_description.json`` (root of the Archive) describes the Archive; its
  ``TemplateFlowVersion`` becomes 2.0.0 once every template is at 2.0.0.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .naming import parse
from .ruleset import TEMPLATEFLOW_VERSION
from .tables import NA, Table, dump_json, json_cell, read_tsv, write_tsv
from .tree import DirectoryTree, Tree, visible

#: A generated atlas description, at the root of a template
DESCRIPTION = re.compile(r'^atlas-([0-9a-zA-Z+]+)_description\.json$')
#: What ``tfmgr generate`` writes in a template, and at the root of the Archive
TEMPLATE_KINDS = ('atlases', 'cohorts')
ARCHIVE_KINDS = ('templates', 'dataset')
#: Root files of the Archive
TEMPLATES_TSV = 'templates.tsv'
DATASET_DESCRIPTION = 'dataset_description.json'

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
    'age_reference',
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
            'weeks': 'Weeks',
            'months': 'Months',
            'years': 'Years',
        },
    },
    'age_reference': {
        'Description': 'What age_min and age_max count from.',
        'Levels': {
            'postnatal': 'Birth: time since birth',
            'postmenstrual': (
                "The first day of the mother's last menstrual period: gestational age at "
                'birth plus time since birth'
            ),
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
                'age_reference': cohort.get('age_reference')
                or ('postnatal' if age[0] is not None else None),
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


class GenerateError(ValueError):
    """The files cannot be generated (malformed metadata, uninstalled templates)."""


@dataclass(frozen=True)
class Change:
    """A generated file to create, update or delete."""

    path: str
    action: str  # 'create', 'update' or 'delete'


def _unreadable(tree: Tree, path: str) -> str:
    """Why a file that the generators need cannot be read."""
    if not tree.exists(path):
        return 'missing'
    if tree.is_annexed(path):
        return 'annexed (files are generated from metadata in git)'
    return 'too large'


def _atlas_outputs(tree: Tree) -> dict[str, str]:
    """The atlas descriptions the atlases table generates (none without a table)."""
    path = f'{tree.name}_atlases.tsv'
    if not tree.exists(path):
        return {}
    data = tree.read_bytes(path)
    if data is None:
        raise GenerateError(f'{tree.name}/{path}: {_unreadable(tree, path)}.')
    table = read_tsv(data)
    if 'atlas_id' not in table.columns:
        raise GenerateError(f'{tree.name}/{path}: no atlas_id column.')
    try:
        expected = atlas_descriptions(table)
    except (TypeError, ValueError, AttributeError) as exc:
        raise GenerateError(
            f'{tree.name}/{path}: cannot generate the descriptions ({exc}).'
        ) from exc
    for name in expected:
        if not DESCRIPTION.match(name):
            raise GenerateError(f'{tree.name}/{path}: not an atlas label: {name}.')
    return expected


def _cohort_outputs(tree: Tree) -> tuple[str, str] | None:
    """The cohorts table and its sidecar, or ``None`` when the template has no cohorts."""
    where = f'{tree.name}/template_description.json'
    data = tree.read_bytes('template_description.json')
    if data is None:
        raise GenerateError(f'{where}: {_unreadable(tree, "template_description.json")}.')
    try:
        description = json.loads(data)
    except ValueError as exc:
        raise GenerateError(f'{where}: not JSON ({exc}).') from exc
    if not isinstance(description, dict):
        raise GenerateError(f'{where}: not a JSON object.')
    block = description.get('cohort')
    if block is not None and not isinstance(block, dict):
        raise GenerateError(f'{where}: "cohort" is not an object.')
    try:
        return cohorts_table(description)
    except (TypeError, ValueError, AttributeError) as exc:
        raise GenerateError(f'{where}: cannot read its cohorts ({exc}).') from exc


def template_outputs(tree: Tree, kinds: Iterable[str] = TEMPLATE_KINDS) -> dict[str, str | None]:
    """The generated files of a template: ``{path: content}``, ``None`` to delete one.

    ``atlases``: an ``atlas-<label>_description.json`` for each row of the atlases table,
    and none without a table (descriptions no row generates are deleted). ``cohorts``:
    ``tpl-<label>_cohorts.tsv`` and its sidecar, from the ``cohort`` block of
    template_description.json (deleted when there is none).

    Files are deleted only when readable metadata says they are not generated: a
    description or atlases table that cannot be read (annexed, not JSON, not an object,
    without an ``atlas_id`` column...) raises :class:`GenerateError`.
    """
    kinds = set(kinds)
    outputs: dict[str, str | None] = {}
    if 'atlases' in kinds:
        expected = _atlas_outputs(tree)
        for path in tree.files():
            if DESCRIPTION.match(path) and path not in expected:
                outputs[path] = None
        outputs.update(expected)
    if 'cohorts' in kinds:
        cohorts = _cohort_outputs(tree)
        paths = (f'{tree.name}_cohorts.tsv', f'{tree.name}_cohorts.json')
        if cohorts is None:
            outputs.update((path, None) for path in paths if tree.exists(path))
        else:
            outputs.update(zip(paths, cohorts, strict=True))
    return outputs


def dataset_description(at_version: bool, current: Mapping | None = None) -> str:
    """The Archive's dataset_description.json.

    ``TemplateFlowVersion`` is the rule set's version when ``at_version`` (every template
    of the Archive is at that version), and otherwise stays as it is: the Archive's checks
    become strict when it changes. No tfmanager version is recorded, so that the file does
    not change when tfmanager does.
    """
    from .ruleset import load_ruleset

    current = current or {}
    version = TEMPLATEFLOW_VERSION if at_version else current.get('TemplateFlowVersion', '1.0.0')
    return dump_json(
        {
            'Name': 'TemplateFlow',
            'BIDSVersion': load_ruleset().bids_version,
            'DatasetType': 'derivative',
            'TemplateFlowVersion': version,
            'License': 'LicenseRef-TemplateFlow-PerTemplate',
            'GeneratedBy': [
                {'Name': 'tfmanager', 'CodeURL': 'https://github.com/templateflow/python-manager'}
            ],
            'ReferencesAndLinks': ['https://doi.org/10.1038/s41592-022-01681-2'],
        }
    )


def archive_outputs(
    root: str | os.PathLike, kinds: Iterable[str] = ARCHIVE_KINDS
) -> dict[str, str]:
    """The generated files at the root of an Archive checkout.

    Every template registered in ``.gitmodules`` must be installed: the table would
    otherwise leave it out.
    """
    from .validate.archive import submodules, template_dirs
    from .validate.core import is_legacy

    root = Path(root)
    kinds = set(kinds)
    names = {p.name for p in template_dirs(root)} | submodules(root)
    absent = sorted(n for n in names if not (root / n).is_dir() or not any((root / n).iterdir()))
    if absent:
        raise GenerateError(f'Templates not installed: {", ".join(absent)}.')
    index = collect_archive(DirectoryTree(root / name) for name in sorted(names))
    outputs = {}
    if 'templates' in kinds:
        outputs[TEMPLATES_TSV] = templates_table(index.descriptions, index.atlases)
    if 'dataset' in kinds:
        current = None
        if (root / DATASET_DESCRIPTION).is_file():
            try:
                current = json.loads((root / DATASET_DESCRIPTION).read_text())
            except ValueError as exc:
                raise GenerateError(f'{DATASET_DESCRIPTION}: {exc}') from exc
        at_version = len(index.descriptions) == len(names) and not any(
            is_legacy(d) for d in index.descriptions.values()
        )
        outputs[DATASET_DESCRIPTION] = dataset_description(at_version, current)
    return outputs


def _current(path: Path) -> bytes | None:
    """Content of a regular file (never through a symlink), else ``None``."""
    if path.is_symlink() or not path.is_file():
        return None
    return path.read_bytes()


def pending(root: str | os.PathLike, outputs: Mapping[str, str | None]) -> list[Change]:
    """What writing ``outputs`` under ``root`` would change."""
    root = Path(root)
    changes = []
    for path, content in sorted(outputs.items()):
        target = root / path
        present = target.is_symlink() or target.exists()
        if content is None:
            if present:
                changes.append(Change(path, 'delete'))
        elif not present:
            changes.append(Change(path, 'create'))
        elif _current(target) != content.encode():
            changes.append(Change(path, 'update'))
    return changes


def pending_tree(tree: Tree, outputs: Mapping[str, str | None]) -> list[Change]:
    """What writing ``outputs`` would change in ``tree`` (e.g. a commit, :class:`GitTree`).

    An annexed file is updated whatever its content: generated files stay in git.
    """
    changes = []
    for path, content in sorted(outputs.items()):
        present = tree.exists(path)
        if content is None:
            if present:
                changes.append(Change(path, 'delete'))
        elif not present:
            changes.append(Change(path, 'create'))
        elif tree.is_annexed(path) or tree.read_bytes(path) != content.encode():
            changes.append(Change(path, 'update'))
    return changes


def write_outputs(
    root: str | os.PathLike, outputs: Mapping[str, str | None], changes: Iterable[Change]
) -> None:
    """Apply ``changes``: each file is replaced atomically (an annex link included)."""
    root = Path(root)
    for change in changes:
        target = root / change.path
        if change.action == 'delete':
            target.unlink()
            continue
        tmp = target.parent / f'.tfmgr-{target.name}'
        tmp.write_bytes(outputs[change.path].encode())
        os.replace(tmp, target)
