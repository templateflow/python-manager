"""The decisions of a migration (``migrate/config/<version>.yaml``), checked before use."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path

import jsonschema
import yaml

from ..ruleset import load_ruleset
from ..tables import read_tsv
from ..validate.licenses import is_global
from ..validate.names import VERSION_LABEL
from ..validate.tables import LOOKUP_COLUMNS

CONFIG_DIR = files('tfmanager.migrate') / 'config'
NAME_KEYS = ('suffix', 'extension')


class ConfigError(ValueError):
    """A config that breaks its schema or contradicts itself."""


@dataclass(frozen=True)
class Rename:
    """A decision about files of one template (``renames``)."""

    id: str
    template: str
    match: dict
    count: int
    why: str
    set: dict = field(default_factory=dict)
    remove: bool = False
    path: str | None = None
    """An exact old path to remove, instead of ``match`` (also for files with no BIDS name)."""

    def matches(self, entities: dict, suffix: str | None, extension: str) -> bool:
        if self.path is not None:
            return False  # it removes one path, whatever its entities
        have = {**entities, 'suffix': suffix, 'extension': extension}
        for key, want in self.match.items():
            value = have.get(key)
            if want is None and value is not None:
                return False
            if isinstance(want, str) and value != want:
                return False
            if isinstance(want, list) and value not in want:
                return False
        return True


@dataclass(frozen=True)
class Edit:
    """Fields to set or remove in a JSON file of one template, after the renames (``edits``)."""

    id: str
    template: str
    path: str
    """The file's new name, relative to the template."""
    why: str
    set: dict = field(default_factory=dict)
    remove: tuple[str, ...] = ()
    create: bool = False
    """Write the file (a sidecar) when it is missing and its data file exists."""

    def apply(self, data: dict) -> dict:
        out = {k: v for k, v in data.items() if k not in self.remove}
        out.update(self.set)
        return out


@dataclass(frozen=True)
class Layout:
    """How to convert lookup tables of one layout to BIDS columns (``tables.layouts``)."""

    id: str
    count: dict
    """``{template: number of tables}`` this layout converts."""
    header: tuple[str, ...] | None
    """The columns as the tables have them (``None``: no header line)."""
    why: str
    columns: dict = field(default_factory=dict)
    """New column -> old column, ``{rgb: [r, g, b]}`` or ``{from: old, values: {old: new}}``."""
    paths: tuple[str, ...] = ()
    """Only these tables (new names, relative to the template)."""
    fields: tuple[str, ...] = ()
    """Names of the fields of headerless tables (split at white space)."""
    split_hemi: dict = field(default_factory=dict)
    """``{L: old column, R: old column}``: one row per label, with ``hemi``."""
    rebuild: str | None = None
    """``gifti``: rows from the label tables of the GIFTI files the table applies to."""
    prefer: dict = field(default_factory=dict)
    """Entities of the GIFTI files whose label table wins when they disagree."""
    describe: dict = field(default_factory=dict)
    evidence: str = ''

    def matches(self, template: str, path: str, header: tuple[str, ...] | None) -> bool:
        if template not in self.count or (self.paths and path not in self.paths):
            return False
        return self.header is None if header is None else self.header == header


@dataclass(frozen=True)
class Source:
    """A lookup table written from its upstream source (``tables.sources``)."""

    id: str
    template: str
    path: str
    """The table's name in the template."""
    file: str
    """Its content, under ``tables/`` next to the config."""
    evidence: str
    why: str
    data: bytes = b''
    replace: bool = False
    """Whether it replaces a table of the template (otherwise, the template has none)."""
    describe: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Participants:
    """How to convert a template's participants table (``participants``)."""

    id: str
    template: str
    header: tuple[str, ...]
    columns: dict
    """New column -> old column (``source_id`` gives ``participant_id``)."""
    describe: dict
    why: str
    repeats: str | None = None
    """A column counting the rows of a participant, merged into one (none: rows are unique)."""
    set: dict = field(default_factory=dict)
    """``{source_id: {column: value}}``: corrections, with their evidence."""
    evidence: str = ''
    file: str | None = None
    """The table to convert when the template has none, under ``participants/`` next to the
    config (its evidence cites the upstream file)."""
    data: bytes = b''


@dataclass(frozen=True)
class LicenseText:
    """The text of a license that tfmanager does not bundle (``licenses.texts``)."""

    license: str
    file: str
    """Its file, under ``licenses/`` next to the config."""
    sha256: str
    url: str
    why: str
    text: str = ''


@dataclass(frozen=True)
class License:
    """The license of a template, an atlas or a subset of files (``licenses.table``).

    An entry with neither ``atlas`` nor ``files`` is the template's: its License field and its
    LICENSE file (``license_file``: ``keep`` the text, after the ``replace`` edits, or
    ``write`` the license's text). An atlas entry gives the License of the atlas; a ``files``
    entry, that of the ``count`` data files whose entities include ``files`` (declared in
    JSON sidecars).
    """

    id: str
    template: str
    license: str
    basis: str
    """``upstream``, ``derived`` (from data under other terms) or ``templateflow`` (no source)."""
    url: str
    why: str
    retrieved: str
    quote: str = ''
    evidence: tuple[str, ...] = ()
    atlas: str | None = None
    files: dict = field(default_factory=dict)
    count: int | None = None
    license_file: str | None = None
    replace: tuple[tuple[str, str], ...] = ()

    @property
    def scope(self) -> str:
        return 'atlas' if self.atlas else 'files' if self.files else 'template'


@dataclass(frozen=True)
class Atlas:
    """A row of a template's atlases table (``atlases``); its license comes from ``licenses``."""

    template: str
    atlas: str
    columns: dict
    """atlases.tsv column -> value (a string, an integer, or a list of strings)."""
    evidence: str
    why: str = ''


@dataclass(frozen=True)
class Config:
    version: str
    policies: dict
    atlas_labels: tuple[dict, ...] = ()
    renames: tuple[Rename, ...] = ()
    res_assign: dict = field(default_factory=dict)
    """``tpl-<label>/<path>`` -> ``{'res': key, 'why': ...}``."""
    gitattributes: str = ''
    edits: tuple[Edit, ...] = ()
    layouts: tuple[Layout, ...] = ()
    sources: tuple[Source, ...] = ()
    participants: tuple[Participants, ...] = ()
    license_texts: tuple[LicenseText, ...] = ()
    licenses: tuple[License, ...] = ()
    atlases: tuple[Atlas, ...] = ()
    digest: str = ''

    def licenses_for(self, template: str) -> list[License]:
        return [item for item in self.licenses if item.template == template]

    def atlases_for(self, template: str) -> list[Atlas]:
        return [item for item in self.atlases if item.template == template]

    def license_text(self, license: str) -> str | None:
        """The text of a license: from the config, or bundled with tfmanager."""
        from ..add import BUNDLED_LICENSES

        for item in self.license_texts:
            if item.license == license:
                return item.text
        if license in BUNDLED_LICENSES:
            return (files('tfmanager') / 'data' / BUNDLED_LICENSES[license]).read_text()
        return None

    def atlas_label(self, template: str, label: str) -> str | None:
        for item in self.atlas_labels:
            if item['template'] == template and item['from'] == label:
                return item['to']
        return None

    def renames_for(self, template: str) -> list[Rename]:
        return [r for r in self.renames if r.template == template]

    def edits_for(self, template: str) -> list[Edit]:
        return [e for e in self.edits if e.template == template]

    def layouts_for(self, template: str) -> list[Layout]:
        return [layout for layout in self.layouts if template in layout.count]

    def sources_for(self, template: str) -> list[Source]:
        return [s for s in self.sources if s.template == template]

    def participants_for(self, template: str) -> Participants | None:
        return next((p for p in self.participants if p.template == template), None)

    def assigned(self, template: str) -> dict[str, str]:
        prefix = f'{template}/'
        return {
            path.removeprefix(prefix): item['res']
            for path, item in self.res_assign.items()
            if path.startswith(prefix)
        }


def _schema() -> dict:
    return json.loads((CONFIG_DIR / 'schema.json').read_text())


def _check(data: dict) -> list[str]:
    """Problems a schema cannot see."""
    rs = load_ruleset()
    extensions = {e for suffix in rs.suffixes.values() for e in suffix['extensions']}
    problems = []
    seen = set()
    for item in data.get('atlas_labels', []):
        key = (item['template'], item['from'])
        if key in seen:
            problems.append(f'atlas_labels: {item["from"]} listed twice for {item["template"]}.')
        seen.add(key)
        to = item['to']
        if not rs.entities['atlas'].valid(to) or not to[:1].isupper() or VERSION_LABEL.match(to):
            problems.append(f'atlas_labels: {to!r} is not an atlas name.')
    froms = {(i['template'], i['from']) for i in data.get('atlas_labels', [])}
    for item in data.get('atlas_labels', []):
        if (item['template'], item['to']) in froms:
            problems.append(f'atlas_labels: {item["to"]} is renamed again (a chain).')
    parts = {
        'renames': data.get('renames', []),
        'edits': data.get('edits', []),
        'tables.layouts': data.get('tables', {}).get('layouts', []),
        'tables.sources': data.get('tables', {}).get('sources', []),
        'participants': data.get('participants', []),
    }
    for part, items in parts.items():
        ids = [r['id'] for r in items]
        for dup in sorted({i for i in ids if ids.count(i) > 1}):
            problems.append(f'{part}: the id {dup} is used twice.')
    for item in parts['tables.layouts']:
        problems += [f'tables.layouts {item["id"]}: {p}' for p in _check_layout(item, rs)]
    templates = [p['template'] for p in parts['participants']]
    for dup in sorted({t for t in templates if templates.count(t) > 1}):
        problems.append(f'participants: {dup} is listed twice.')
    for item in parts['participants']:
        unknown = sorted(set(item['columns'].values()) - set(item['header']) - {None})
        if unknown:
            problems.append(f'participants {item["id"]}: no column {", ".join(unknown)}.')
        wanted = (set(item['columns']) | {item.get('repeats')}) - {'source_id', None}
        for source, values in item.get('set', {}).items():
            unknown = sorted(set(values) - set(item['columns']) - {'source_id'})
            if unknown:
                problems.append(f'participants {item["id"]}: set {source}: no {unknown}.')
        if set(item['describe']) != wanted:
            problems.append(f'participants {item["id"]}: describe exactly {sorted(wanted)}.')
    for item in data.get('edits', []):
        if item.get('create') and item.get('remove'):
            problems.append(f'edits {item["id"]}: a file it creates has nothing to remove.')
        both = set(item.get('set', {})) & set(item.get('remove', []))
        if both:
            problems.append(f'edits {item["id"]}: sets and removes {", ".join(sorted(both))}.')
    for item in data.get('renames', []):
        if 'path' in item and not item.get('remove'):
            problems.append(f'renames {item["id"]}: a path decision removes its file.')
        for part in ('match', 'set'):
            for key, value in item.get(part, {}).items():
                if key in NAME_KEYS:
                    # A name always keeps a suffix and an extension (null: the schema says no)
                    if part == 'set' and key == 'suffix' and value not in rs.suffixes:
                        problems.append(f'renames {item["id"]}: unknown suffix {value!r}.')
                    if part == 'set' and key == 'extension' and value not in extensions:
                        problems.append(f'renames {item["id"]}: unknown extension {value!r}.')
                    continue
                entity = rs.entities.get(key)
                if entity is None:
                    problems.append(f'renames {item["id"]}: unknown entity {key!r}.')
                elif part == 'set' and value is not None and not entity.valid(value):
                    problems.append(f'renames {item["id"]}: {key}-{value} is not valid.')
    return problems


def _check_layout(item: dict, rs) -> list[str]:
    """Problems of a ``tables.layouts`` entry."""
    problems = []
    header, fields = item['header'], item.get('fields')
    if header is None and not (fields and item.get('paths')):
        problems.append('a table without header needs fields and paths.')
    if header is not None and fields:
        problems.append('fields are for tables without header.')
    have = set(header or fields or ())
    split = item.get('split_hemi', {})
    missing = set(split.values()) - have
    if split:
        have = (have - set(split.values())) | {'index', 'hemi'}
    for spec in item.get('columns', {}).values():
        if isinstance(spec, str):
            missing |= {spec} - have
        elif 'rgb' in spec:
            missing |= set(spec['rgb']) - have
        else:
            missing |= {spec['from']} - have
    if missing:
        problems.append(f'no column {", ".join(sorted(missing))} in the header.')
    extra = {c for c in item.get('columns', {}) if c not in LOOKUP_COLUMNS}
    if item.get('rebuild') is None and set(item.get('describe', {})) != extra:
        problems.append(f'describe exactly the extra columns {sorted(extra)}.')
    unknown = sorted(set(item.get('prefer', {})) - set(rs.entities))
    if unknown:
        problems.append(f'prefer: unknown entities {", ".join(unknown)}.')
    return problems


def _source_data(item: dict, base) -> tuple[bytes, list[str]]:
    """The content of a ``tables.sources`` entry, and its problems."""
    if '..' in item['file'].split('/'):
        return b'', [f'tables.sources {item["id"]}: {item["file"]} leaves tables/.']
    path = base / 'tables' / item['file']
    try:
        data = path.read_bytes()
    except OSError:
        return b'', [f'tables.sources {item["id"]}: no file tables/{item["file"]}.']
    table = read_tsv(data)
    problems = [f'tables.sources {item["id"]}: {p}.' for p in table.problems]
    if table.columns[:2] != ['index', 'name']:
        problems.append(f'tables.sources {item["id"]}: the columns start with index, name.')
    extra = sorted(set(table.columns) - set(LOOKUP_COLUMNS) - set(item.get('describe', {})))
    if extra:
        problems.append(f'tables.sources {item["id"]}: describe {", ".join(extra)}.')
    return data, problems


def _participants_data(item: dict, base) -> tuple[bytes, list[str]]:
    """The table of a ``participants`` entry with a ``file``, and its problems."""
    where = f'participants {item["id"]}'
    if '..' in item['file'].split('/'):
        return b'', [f'{where}: {item["file"]} leaves participants/.']
    try:
        data = (base / 'participants' / item['file']).read_bytes()
    except OSError:
        return b'', [f'{where}: no file participants/{item["file"]}.']
    table = read_tsv(data)
    problems = [f'{where}: {p}.' for p in table.problems]
    if table.columns != list(item['header']):
        problems.append(f'{where}: the columns of {item["file"]} are not its header.')
    return data, problems


def _license_texts(data: dict, base) -> tuple[list[LicenseText], list[str]]:
    """The ``licenses.texts`` entries, read from ``licenses/`` next to the config."""
    from .. import licenses

    texts, problems, seen = [], [], set()
    for item in data.get('licenses', {}).get('texts', []):
        where = f'licenses.texts {item["license"]}'
        result = licenses.check(item['license'])
        if not result.valid or result.normalized != item['license'] or result.deprecated:
            problems.append(f'{where}: not a canonical SPDX identifier.')
        if item['license'] in seen:
            problems.append(f'{where}: listed twice.')
        seen.add(item['license'])
        text = ''
        if '..' in item['file'].split('/'):
            problems.append(f'{where}: {item["file"]} leaves licenses/.')
        else:
            try:
                raw = (base / 'licenses' / item['file']).read_bytes()
            except OSError:
                problems.append(f'{where}: no file licenses/{item["file"]}.')
            else:
                if hashlib.sha256(raw).hexdigest() != item['sha256']:
                    problems.append(f'{where}: licenses/{item["file"]} does not match its sha256.')
                text = raw.decode()
        texts.append(LicenseText(**{**item, 'text': text}))
    return texts, problems


def _license_table(data: dict, texts: list[LicenseText]) -> tuple[list[License], list[str]]:
    """The ``licenses.table`` entries, and what contradicts them."""
    from .. import licenses
    from ..add import BUNDLED_LICENSES

    rs = load_ruleset()
    have = {t.license for t in texts} | set(BUNDLED_LICENSES)
    entries, problems = [], []
    for item in data.get('licenses', {}).get('table', []):
        where = f'licenses.table {item["id"]}'
        entry = License(
            id=item['id'],
            template=item['template'],
            license=item['license'],
            basis=item['basis'],
            url=item['url'],
            why=item['why'],
            retrieved=str(item['retrieved']),
            quote=item.get('quote', ''),
            evidence=tuple(item.get('evidence', ())),
            atlas=item.get('atlas'),
            files=dict(item.get('files', {})),
            count=item.get('count'),
            license_file=item.get('license_file'),
            replace=tuple((r['old'], r['new']) for r in item.get('replace', ())),
        )
        entries.append(entry)
        result = licenses.check(entry.license)
        if not result.valid or result.normalized != entry.license or result.deprecated:
            problems.append(f'{where}: {entry.license!r} is not a canonical SPDX expression.')
        if not entry.quote and entry.basis != 'templateflow':
            problems.append(f'{where}: quote the upstream statement (basis {entry.basis}).')
        if (entry.scope == 'template') != (entry.license_file is not None):
            problems.append(f'{where}: license_file is for the template entry, and only it.')
        if entry.replace and entry.license_file != 'keep':
            problems.append(f'{where}: replace edits a kept LICENSE.')
        if (entry.scope == 'files') != (entry.count is not None):
            problems.append(f'{where}: count is for files entries, and only them.')
        unknown = sorted(set(entry.files) - set(rs.entities))
        if unknown:
            problems.append(f'{where}: unknown entities {", ".join(unknown)}.')
        if entry.license_file == 'write' and entry.license not in have:
            problems.append(f'{where}: no text for {entry.license} (licenses.texts).')
    keys = [(e.template, e.scope, e.atlas, tuple(sorted(e.files.items()))) for e in entries]
    for i, key in enumerate(keys):
        if keys.index(key) != i:
            problems.append(f'licenses.table {entries[i].id}: a second entry for the same files.')
    ids = [e.id for e in entries]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        problems.append(f'licenses.table: the id {dup} is used twice.')
    # Licenses other than the template's need their text in docs/licenses/, unless the Archive
    # holds it (SPDX-listed texts that name no copyright holder)
    own = {e.template: e.license for e in entries if e.scope == 'template'}
    for entry in entries:
        if entry.scope != 'template' and entry.license != own.get(entry.template):
            for key in licenses.check(entry.license).identifiers:
                if not is_global(key) and key not in have:
                    problems.append(f'licenses.table {entry.id}: no text for {key}.')
    return entries, problems


def _atlas_rows(data: dict, table: list[License]) -> tuple[list[Atlas], list[str]]:
    """The rows of the atlases tables: one per atlas, each with a license, people as "Family I"."""
    from ..validate.atlases import PERSON

    licensed = {(item.template, item.atlas) for item in table if item.atlas}
    rows, problems, seen = [], [], set()
    for item in data.get('atlases', []):
        key = (item['template'], item['atlas'])
        where = f'atlases {item["template"]} {item["atlas"]}'
        if key in seen:
            problems.append(f'{where}: listed twice.')
        seen.add(key)
        if key not in licensed:
            problems.append(f'{where}: no entry of licenses.table gives its license.')
        for column in ('authors', 'curators'):
            for person in item.get(column, []):
                if not PERSON.match(person):
                    problems.append(f'{where}: {column} {person!r} is not "Family I".')
        if item.get('derived_from_atlas') == item['atlas']:
            problems.append(f'{where}: derived from itself.')
        columns = {
            k: v for k, v in item.items() if k not in ('template', 'atlas', 'evidence', 'why')
        }
        rows.append(
            Atlas(
                template=item['template'],
                atlas=item['atlas'],
                columns=columns,
                evidence=item['evidence'],
                why=item.get('why', ''),
            )
        )
    return rows, problems


def load_config(path: str | Path | None = None, version: str = '2.0.0') -> Config:
    """Load and check a config (by default, the one shipped for ``version``).

    The tables of ``tables.sources`` are read from ``tables/`` next to the config, those of
    ``participants`` from ``participants/``.
    """
    base = Path(path).parent if path else CONFIG_DIR
    text = Path(path).read_text() if path else (CONFIG_DIR / f'{version}.yaml').read_text()
    data = yaml.safe_load(text)
    try:
        jsonschema.validate(data, _schema())
    except jsonschema.ValidationError as exc:
        where = '/'.join(str(p) for p in exc.absolute_path)
        raise ConfigError(f'{where or "config"}: {exc.message}') from exc
    problems = _check(data)
    sources = []
    for item in data.get('tables', {}).get('sources', []):
        content, found = _source_data(item, base)
        problems += found
        sources.append(
            Source(
                id=item['id'],
                template=item['template'],
                path=item['path'],
                file=item['file'],
                evidence=item['evidence'],
                why=item['why'],
                data=content,
                replace=item.get('replace', False),
                describe=dict(item.get('describe', {})),
            )
        )
    tables = {}
    for item in data.get('participants', []):
        if 'file' in item:
            tables[item['id']], found = _participants_data(item, base)
            problems += found
    texts, found = _license_texts(data, base)
    problems += found
    table, found = _license_table(data, texts)
    problems += found
    atlases, found = _atlas_rows(data, table)
    problems += found
    if problems:
        raise ConfigError('\n'.join(problems))
    # The digest covers the files the config cites (tables, license texts)
    digest = hashlib.sha256(text.encode())
    for item in sources:
        digest.update(f'\0tables/{item.file}\0'.encode() + item.data)
    for item in data.get('participants', []):
        if 'file' in item:
            digest.update(f'\0participants/{item["file"]}\0'.encode() + tables[item['id']])
    for item in texts:
        digest.update(f'\0licenses/{item.file}\0{item.text}'.encode())
    return Config(
        version=data['version'],
        policies=data['policies'],
        atlas_labels=tuple(data.get('atlas_labels', [])),
        renames=tuple(
            Rename(
                id=r['id'],
                template=r['template'],
                match=r.get('match', {}),
                count=r['count'],
                why=r['why'],
                set=r.get('set', {}),
                remove=r.get('remove', False),
                path=r.get('path'),
            )
            for r in data.get('renames', [])
        ),
        res_assign=dict(data.get('res_assign', {})),
        gitattributes=data.get('gitattributes', ''),
        edits=tuple(
            Edit(
                id=e['id'],
                template=e['template'],
                path=e['path'],
                why=e['why'],
                set=e.get('set', {}),
                remove=tuple(e.get('remove', ())),
                create=e.get('create', False),
            )
            for e in data.get('edits', [])
        ),
        layouts=tuple(
            Layout(
                id=item['id'],
                count=dict(item['count']),
                header=None if item['header'] is None else tuple(item['header']),
                why=item['why'],
                columns=dict(item.get('columns', {})),
                paths=tuple(item.get('paths', ())),
                fields=tuple(item.get('fields', ())),
                split_hemi=dict(item.get('split_hemi', {})),
                rebuild=item.get('rebuild'),
                prefer=dict(item.get('prefer', {})),
                describe=dict(item.get('describe', {})),
                evidence=item.get('evidence', ''),
            )
            for item in data.get('tables', {}).get('layouts', [])
        ),
        sources=tuple(sources),
        participants=tuple(
            Participants(
                id=item['id'],
                template=item['template'],
                header=tuple(item['header']),
                columns=dict(item['columns']),
                describe=dict(item['describe']),
                why=item['why'],
                repeats=item.get('repeats'),
                set=dict(item.get('set', {})),
                evidence=item.get('evidence', ''),
                file=item.get('file'),
                data=tables.get(item['id'], b''),
            )
            for item in data.get('participants', [])
        ),
        license_texts=tuple(texts),
        licenses=tuple(table),
        atlases=tuple(atlases),
        digest=digest.hexdigest(),
    )


def proposal(template: str, match: dict, count: int, n: int = 1) -> str:
    """A ``renames`` entry to fill in, for files no rule covers (M101).

    >>> print(proposal('tpl-X', {'suffix': 'roi', 'extension': '.shape.gii'}, 4), end='')
    - id: X-1
      template: tpl-X
      match: {suffix: "roi", extension: ".shape.gii"}
      set: {}  # the new entities, suffix or extension (or remove: true)
      count: 4
      why: ...
    """
    body = ', '.join(f'{k}: {json.dumps(v)}' for k, v in match.items())
    ident = re.sub(r'[^A-Za-z0-9-]', '-', template.removeprefix('tpl-'))
    return (
        f'- id: {ident}-{n}\n  template: {template}\n  match: {{{body}}}\n'
        '  set: {}  # the new entities, suffix or extension (or remove: true)\n'
        f'  count: {count}\n  why: ...\n'
    )
