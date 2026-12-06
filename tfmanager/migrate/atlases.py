"""T04: the atlases table of a template, from the cited rows of the config (``atlases``).

* ``tpl-<label>_atlases.tsv`` has one row per atlas of the template's files: the config's
  columns, the license of the atlas's entry in ``licenses``, and ``readme`` when the
  template has a page for the atlas (``docs/atlases/<label>.md``, in the template or
  written by hand); the columns are those of BIDS and TemplateFlow (``ATLAS_COLUMNS``) that
  some row fills, in that order;
* the JSON sidecars of the files of those atlases lose the fields of the atlas as a whole:
  those of the atlas description (``ATLAS_LEVEL_FIELDS``, TF608) and the fields that
  described the atlas before 2.0 (``FORMER_FIELDS``). Fields about the files stay
  (Description, Provenance, DeprecationNote, Source...);
* T08 then generates ``atlas-<label>_description.json`` from the table.

An atlas without a row in the config gets M212: the table leaves it out and its sidecars stay
as they are. A row whose atlas has no file is a stale decision (M108).
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from ..generate import ATLAS_COLUMNS
from ..naming import parse
from ..tables import NA, dump_json, write_tsv
from ..validate.atlases import ATLAS_LEVEL_FIELDS
from .config import Config
from .findings import Finding
from .lookups import Write

CODE = 'T04'
#: Fields that described the whole atlas in sidecars before 2.0 (DiedrichsenLab's and
#: TemplateFlow's): the row of the atlases table holds what they said
FORMER_FIELDS = (
    'Name',
    'ShortDesc',
    'LongDesc',
    'IsDerivedFrom',
    'BIDSVersion',
    'Maps',
    'Type',
    'MapDesc',
)
SIDECAR_FIELDS = ATLAS_LEVEL_FIELDS + FORMER_FIELDS


def table_path(template: str) -> str:
    return f'{template}_atlases.tsv'


def page_path(label: str) -> str:
    """The page of an atlas, whose path the ``readme`` column of its row gives."""
    return f'docs/atlases/{label}.md'


def _cell(value) -> str:
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def atlases_table(rows: list[dict]) -> str:
    """The atlases table of ``rows`` (column -> value; lists become JSON arrays).

    >>> print(atlases_table([{'atlas_id': 'atlas-A', 'name': 'A', 'license': 'CC0-1.0',
    ...                       'authors': ['Doe J']},
    ...                      {'atlas_id': 'atlas-B', 'name': 'B', 'license': 'MIT'}]), end='')
    atlas_id	name	license	authors
    atlas-A	A	CC0-1.0	["Doe J"]
    atlas-B	B	MIT	n/a
    """
    used = {c for row in rows for c in row}
    columns = [c for c, level in ATLAS_COLUMNS.items() if level == 'required' or c in used]
    cells = [{c: _cell(row[c]) if c in row else NA for c in columns} for row in rows]
    return write_tsv(columns, cells)


def plan_atlases(
    template: str,
    files: dict[str, bytes | None],
    write: Write,
    config: Config,
    pages: Iterable[str] = (),
) -> list[Finding]:
    """T04 for one template: write its atlases table and clean the sidecars of its atlases.

    ``pages`` are the paths of files written by hand later (T10), which the ``readme``
    column may point to, besides the files of the template.
    """
    findings: list[Finding] = []
    parsed = {p: parse(p) for p in sorted(files, key=str.encode)}
    parsed = {p: f for p, f in parsed.items() if f.is_bids}
    labels = {f.entities['atlas'] for f in parsed.values() if 'atlas' in f.entities}
    rows = {item.atlas: item for item in config.atlases_for(template)}
    licenses = {item.atlas: item.license for item in config.licenses_for(template) if item.atlas}

    for label in sorted(set(rows) - labels):
        message = f'atlas-{label} has a row in the config but no file (after the renames).'
        findings.append(Finding('M108', f'atlases/{template}/{label}', message))
    for label in sorted(labels - set(rows)):
        message = f'atlas-{label} has no row in the config: {table_path(template)} leaves it out.'
        findings.append(Finding('M212', table_path(template), message))

    described = sorted(labels & set(rows), key=str.encode)
    present = {p for p, data in files.items() if data is not None} | set(pages)
    if described:
        table = [
            {
                'atlas_id': f'atlas-{label}',
                'name': rows[label].columns['name'],
                'license': licenses[label],
                **{k: v for k, v in rows[label].columns.items() if k != 'name'},
                **({'readme': page_path(label)} if page_path(label) in present else {}),
            }
            for label in described
        ]
        write(table_path(template), atlases_table(table).encode(), CODE)

    for path, f in parsed.items():
        if f.extension != '.json' or f.entities.get('atlas') not in described:
            continue
        data = files.get(path)
        try:
            sidecar = json.loads(data) if data is not None else None
        except ValueError:
            continue  # reported by TF300
        if not isinstance(sidecar, dict):
            continue
        kept = {k: v for k, v in sidecar.items() if k not in SIDECAR_FIELDS}
        if kept != sidecar:
            write(path, dump_json(kept).encode(), CODE)
    return findings


def changes_item(template: str, before: dict, after: dict, done: dict) -> str | None:
    """T11: what T04 changed, for CHANGES (``None`` when nothing).

    >>> item = changes_item('tpl-X', {'a.json': b'{}'}, {'tpl-X_atlases.tsv': b'', 'a.json': b''},
    ...                     {'tpl-X_atlases.tsv': ['T04'], 'a.json': ['T04']})
    >>> item[:43]
    'Atlases: tpl-X_atlases.tsv describes the at'
    >>> item[-51:]
    'fields of the atlas as a whole left 1 JSON sidecar.'
    """
    path = table_path(template)
    if path not in after:
        return None
    sidecars = sorted(
        p for p, codes in done.items() if CODE in codes and p.endswith('.json') and p in before
    )
    item = (
        f'Atlases: {path} describes the atlases (each row generates its'
        ' atlas-<label>_description.json)'
    )
    if sidecars:
        n = len(sidecars)
        item += f'; fields of the atlas as a whole left {n} JSON sidecar{"s" * (n != 1)}'
    return item + '.'
