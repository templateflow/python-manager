"""T07: licenses, from the cited table of the config (``licenses``).

* template_description.json takes the License of the template's entry;
* LICENSE starts with ``SPDX-License-Identifier: <License>``, a blank line and its text: the
  text it has (``keep``, after the entry's ``replace`` edits; a header it had is dropped) or
  the license's text (``write``, from the config or bundled with tfmanager);
* JSON sidecars that state a License take that of the entry of their files, or of their
  atlas (otherwise M203: the value stays);
* the files of a ``files`` entry declare its license in JSON sidecars: one per directory and
  suffix when such a sidecar reaches those files only, one per file otherwise;
* the rows of the atlases table take the license of their atlas's entry (T08 then generates
  the atlas descriptions from them);
* ``docs/licenses/<id>.txt`` holds the text of each license that the sidecars or the atlases
  table use and the template's License does not include (M211 when no text is known), except
  those the Archive holds: SPDX-listed licenses whose text names no copyright holder (TF805).
"""

from __future__ import annotations

import json
from collections import defaultdict

from .. import licenses
from ..generate import atlas_label
from ..naming import FileName, parse, serialize
from ..ruleset import RuleSet
from ..tables import NA, dump_json, read_tsv, write_tsv
from ..validate.licenses import LICENSES_DIR, is_global
from .config import Config, License
from .findings import Finding
from .lookups import Write

DESCRIPTION = 'template_description.json'
LICENSE = 'LICENSE'
CODE = 'T07'


def license_file(expression: str, text: str) -> str:
    """A LICENSE: the SPDX header, a blank line and the text.

    >>> license_file('CC0-1.0', 'Text.')
    'SPDX-License-Identifier: CC0-1.0\\n\\nText.\\n'
    """
    return f'SPDX-License-Identifier: {expression}\n\n{_ended(text)}'


def strip_header(text: str) -> str:
    """The text of a LICENSE without its SPDX header line (and the blank lines after it).

    >>> strip_header('SPDX-License-Identifier: MIT\\n\\nText.\\n')
    'Text.\\n'
    >>> strip_header('Text.\\n')
    'Text.\\n'
    """
    if licenses.header(text) is None:
        return text.lstrip('\n')
    return text.lstrip('﻿').partition('\n')[2].lstrip('\n')


def apply_edits(text: str, edits: tuple[tuple[str, str], ...]) -> tuple[str, list[str]]:
    """Apply the ``replace`` edits of an entry: each old text must occur once.

    An old text that is absent while its new text is there was replaced already.

    >>> apply_edits('a b', (('a', 'c'),))
    ('c b', [])
    >>> apply_edits('c b', (('a', 'c'),))
    ('c b', [])
    >>> apply_edits('d b', (('a', 'c'),))[1]
    ["'a' is not in LICENSE."]
    """
    problems = []
    for old, new in edits:
        count = text.count(old)
        if count == 1:
            text = text.replace(old, new)
        elif count > 1:
            problems.append(f'{old!r} is {count} times in LICENSE.')
        elif new not in text:
            problems.append(f'{old!r} is not in LICENSE.')
    return text, problems


def _ended(text: str) -> str:
    return text if text.endswith('\n') else text + '\n'


def _json(files: dict[str, bytes | None], path: str):
    data = files.get(path)
    if data is None:
        return None
    try:
        return json.loads(data)
    except ValueError:
        return None  # reported by TF300


def _ids(expression) -> set[str]:
    if not isinstance(expression, str):
        return set()
    result = licenses.check(expression)
    return set(result.identifiers) if result.valid else set()


def _sidecar_path(dirname: str, entities: dict, suffix: str, order: list[str]) -> str:
    name = serialize(FileName(path='', entities=entities, suffix=suffix, extension='.json'), order)
    return f'{dirname}/{name}' if dirname else name


def _under(path_dir: str, dirname: str) -> bool:
    return not dirname or path_dir == dirname or path_dir.startswith(dirname + '/')


def _sidecars(
    entry: License, parsed: dict[str, FileName], order: list[str]
) -> tuple[list[str], str | None]:
    """The sidecars that declare the license of a ``files`` entry (or why there are none)."""
    data = {p: f for p, f in parsed.items() if f.extension != '.json' and f.suffix}
    hits = sorted(
        (p for p, f in data.items() if entry.files.items() <= f.entities.items()), key=str.encode
    )
    if len(hits) != entry.count:
        return [], f'{len(hits)} files match {entry.files}, not {entry.count}.'
    groups: dict[tuple[str, str], list[FileName]] = defaultdict(list)
    for path in hits:
        f = parsed[path]
        groups[f.dirname, f.suffix].append(f)
    out = []
    for (dirname, suffix), group in sorted(groups.items()):
        common = {
            k: v
            for k, v in group[0].entities.items()
            if all(g.entities.get(k) == v for g in group)
        }
        reach = {
            p
            for p, f in data.items()
            if f.suffix == suffix
            and _under(f.dirname, dirname)
            and common.items() <= f.entities.items()
        }
        if reach == {g.path for g in group}:
            out.append(_sidecar_path(dirname, common, suffix, order))
        else:
            out += [_sidecar_path(g.dirname, g.entities, suffix, order) for g in group]
    return out, None


def plan_licenses(
    template: str,
    files: dict[str, bytes | None],
    write: Write,
    config: Config,
    rs: RuleSet,
) -> list[Finding]:
    """T07 on the files of a template (after the renames and the other transforms)."""
    findings: list[Finding] = []
    entries = config.licenses_for(template)
    own = next((e for e in entries if e.scope == 'template'), None)
    by_atlas = {e.atlas: e for e in entries if e.scope == 'atlas'}
    subsets = [e for e in entries if e.scope == 'files']
    parsed = {p: parse(p) for p in sorted(files, key=str.encode)}
    parsed = {p: f for p, f in parsed.items() if f.is_bids}

    # template_description.json and LICENSE
    if own is None:
        message = 'No license in the config: License and LICENSE stay as they are.'
        findings.append(Finding('M203', DESCRIPTION, message))
    else:
        desc = _json(files, DESCRIPTION)
        if isinstance(desc, dict) and desc.get('License') != own.license:
            write(DESCRIPTION, dump_json({**desc, 'License': own.license}).encode(), CODE)
        text = None
        if own.license_file == 'write':
            text = config.license_text(own.license)
            if text is None:
                message = f'No text for {own.license} (licenses.texts).'
                findings.append(Finding('M211', LICENSE, message))
        elif files.get(LICENSE) is None:
            what = 'annexed' if LICENSE in files else 'missing'
            message = f'license_file is keep, but LICENSE is {what}.'
            findings.append(Finding('M108', f'licenses/{own.id}', message))
        else:
            text, problems = apply_edits(strip_header(files[LICENSE].decode()), own.replace)
            for problem in problems:
                findings.append(Finding('M108', f'licenses/{own.id}', problem))
        if text is not None:
            write(LICENSE, license_file(own.license, text).encode(), CODE)

    # Every atlas entry has files (atlases without entry: M203 where a sidecar says License)
    labels = {f.entities['atlas'] for f in parsed.values() if 'atlas' in f.entities}
    for label in sorted(set(by_atlas) - labels):
        message = f'No file of the template has the atlas {label}.'
        findings.append(Finding('M108', f'licenses/{by_atlas[label].id}', message))

    # The License that JSON sidecars state follows their entry
    def entry_of(f: FileName) -> License | None:
        for entry in subsets:
            if entry.files.items() <= f.entities.items():
                return entry
        return by_atlas.get(f.entities.get('atlas'))

    for path, f in parsed.items():
        data = _json(files, path) if f.extension == '.json' else None
        if not isinstance(data, dict) or 'License' not in data:
            continue
        entry = entry_of(f)
        if entry is None:
            message = f'No license in the config for its files: License {data["License"]!r} stays.'
            findings.append(Finding('M203', path, message))
        elif data['License'] != entry.license:
            write(path, dump_json({**data, 'License': entry.license}).encode(), CODE)

    # Subsets of files: sidecars
    for entry in subsets:
        paths, problem = _sidecars(entry, parsed, rs.order)
        if problem:
            findings.append(Finding('M108', f'licenses/{entry.id}', problem))
        for path in paths:
            data = {} if path not in files else _json(files, path)
            if not isinstance(data, dict):
                message = f'{path} is not a JSON object (or is annexed).'
                findings.append(Finding('M108', f'licenses/{entry.id}', message))
            elif path not in files or data.get('License') != entry.license:
                write(path, dump_json({**data, 'License': entry.license}).encode(), CODE)

    # The atlases table: each row takes the license of its atlas's entry
    atlases = f'{template}_atlases.tsv'
    if files.get(atlases) is not None and by_atlas:
        table = read_tsv(files[atlases])
        rows = []
        for row in table.rows:
            entry = by_atlas.get(atlas_label(row.get('atlas_id', NA)))
            rows.append(row if entry is None else {**row, 'license': entry.license})
        if 'atlas_id' in table.columns and rows != table.rows:
            columns = table.columns
            if 'license' not in columns:
                columns = [*columns[:2], 'license', *columns[2:]]
            write(atlases, write_tsv(columns, rows).encode(), CODE)

    # docs/licenses: the texts of the licenses that parts of the template use, unless they are the
    # Archive's (SPDX-listed texts that name no copyright holder)
    desc = _json(files, DESCRIPTION)
    template_ids = _ids(desc.get('License')) if isinstance(desc, dict) else set()
    used: set[str] = set()
    for path in sorted(files, key=str.encode):
        data = _json(files, path) if path.endswith('.json') and path != DESCRIPTION else None
        if isinstance(data, dict) and 'License' in data and parse(path).is_bids:
            used |= _ids(data['License'])
    if files.get(atlases) is not None:
        table = read_tsv(files[atlases])
        if 'license' in table.columns:
            for value in table.column('license'):
                used |= _ids(value)
    for key in sorted(k for k in used - template_ids if not is_global(k)):
        path = f'{LICENSES_DIR}{key}.txt'
        text = config.license_text(key)
        if text is not None:
            write(path, _ended(text).encode(), CODE)
        elif files.get(path) is None:
            message = f'{key} is used, but neither tfmanager nor the config has its text.'
            findings.append(Finding('M211', path, message))
    return findings


def _listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f'{", ".join(items[:-1])} and {items[-1]}'


def changes_item(
    config: Config,
    template: str,
    before: dict[str, bytes | None],
    after: dict[str, bytes | None],
    done: dict[str, list[str]],
    old: object,
) -> str | None:
    """T11: what the entry of CHANGES says about licenses (``None``: nothing changed).

    ``before`` and ``after`` are the files before and after the transforms, ``done`` the
    transforms that wrote each, ``old`` the License the template had.
    """
    parts = []
    desc = _json(after, DESCRIPTION)
    new = desc.get('License') if isinstance(desc, dict) else None
    if new is not None and new != old:
        parts.append(f'License {new}' + ('' if old is None else f' (was {old!r})'))
    own = next((e for e in config.licenses_for(template) if e.scope == 'template'), None)
    was, now = before.get(LICENSE), after.get(LICENSE)
    if now is not None and now != was and CODE in done.get(LICENSE, ()):
        if was is None or (own is not None and own.license_file == 'write'):
            parts.append(f'LICENSE holds the text of {new}')
        elif strip_header(was.decode()) == strip_header(now.decode()):
            parts.append('LICENSE starts with its SPDX-License-Identifier line')
        else:
            parts.append(
                'LICENSE starts with its SPDX-License-Identifier line, parts of its text updated'
            )
    ours = sorted(p for p, codes in done.items() if CODE in codes)
    sidecars = [p for p in ours if p.endswith('.json') and p != DESCRIPTION]
    if sidecars:
        parts.append(f'License of {len(sidecars)} JSON sidecar{"s" if len(sidecars) > 1 else ""}')
    atlases = f'{template}_atlases.tsv'
    if atlases in ours and before.get(atlases) is not None:
        was = {row.get('atlas_id'): row.get('license') for row in read_tsv(before[atlases]).rows}
        rows = read_tsv(after[atlases]).rows
        count = sum(row.get('license') != was.get(row.get('atlas_id')) for row in rows)
        parts.append(f'License of {count} atlas{"es" if count > 1 else ""} in {atlases}')
    texts = [p[len(LICENSES_DIR) : -len('.txt')] for p in ours if p.startswith(LICENSES_DIR)]
    if texts:
        what = 'texts' if len(texts) > 1 else 'text'
        parts.append(f'{LICENSES_DIR} has the {what} of {_listed(texts)}')
    return f'Licenses: {"; ".join(parts)}.' if parts else None
