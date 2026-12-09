"""Lookup and participants tables in TemplateFlow 2.0: transforms T01 to T03, and their check.

* T01: every lookup table (``_dseg.tsv``, ``_probseg.tsv``) takes the BIDS columns
  (``index``, ``name``, ``abbreviation``, ``color``, ``mapping``) and the TSV format (UTF-8,
  LF, tabs, ``n/a``, no quotes), rows sorted by index. A config layout
  (``tables.layouts``) says how tables of other columns convert, and describes the extra
  columns it keeps in the table's JSON sidecar; a layout may rebuild the tables of a surface
  atlas from the label tables of its GIFTI files (one table, or one per hemisphere when the
  hemispheres differ). Column descriptions of columns no table has any more are removed.
* T02: lookup tables written from their upstream source (``tables.sources``).
* T03: the participants table takes ``participant_id`` (``sub-`` and the alphanumeric
  characters of the original identifier, kept in ``source_id``) and a JSON sidecar.

Then every lookup table is checked against the facts about its images (:mod:`.labels`,
:mod:`.headers`): label values without a row block the plan (M206), and so do 4D
probabilistic segmentations whose table does not number their volumes from 1; rows without
voxels in any image (M207) and images that are not integer (M208) are noted.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable

from ..naming import parse
from ..tables import NA, dump_json, read_tsv, write_tsv
from ..tree import MappingTree
from ..validate.core import Context
from ..validate.tables import LOOKUP_COLUMNS, applicable, lookup_for
from .config import Config, Layout
from .findings import Finding
from .headers import HeaderIndex
from .labels import VOLUMES, LabelIndex
from .names import Name

SEGMENTATIONS = ('dseg', 'probseg')
#: Fields of a JSON sidecar that describe a column
COLUMN_FIELDS = ('Description', 'LongName', 'Levels', 'Units')
INTEGER = re.compile(r'^-?[0-9]+$')
#: Stored values closer than this to integers are integers (rounding errors)
NUMERIC = 1e-4
#: How participant_id and source_id are described
PARTICIPANT_COLUMNS = {
    'participant_id': {
        'Description': 'The participant: sub- and the letters and digits of source_id.'
    },
    'source_id': {'Description': 'The identifier of the participant in the source data.'},
}

Write = Callable[[str, bytes, str], None]


def _cell(value: str) -> str:
    """A cell without surrounding spaces and quotes (``n/a`` when empty)."""
    value = value.strip()
    if len(value) > 1 and value[0] == value[-1] == '"':
        value = value[1:-1].replace('""', '"').strip()
    return value or NA


def _lines(data: bytes) -> list[str]:
    text = data.decode('utf-8-sig', 'replace').replace('\r\n', '\n').replace('\r', '\n')
    return [line for line in text.split('\n') if line.strip()]


def _sorted(rows: list[dict]) -> list[dict]:
    if all(INTEGER.match(r.get('index', '')) for r in rows):
        return sorted(rows, key=lambda r: int(r['index']))
    return rows  # TF403 reports the indices


def _proposal(template: str, header: tuple[str, ...]) -> str:
    ident = re.sub(r'[^A-Za-z0-9-]', '-', template.removeprefix('tpl-'))
    columns = ', '.join(json.dumps(c) for c in header)
    return (
        f'- id: {ident}-table\n  count: {{{template}: 1}}\n  header: [{columns}]\n'
        '  columns: {index: ..., name: ...}  # new column: old column\n'
        '  describe: {}  # the extra columns kept\n  why: ...\n'
    )


def _layout_for(
    layouts: list[Layout], template: str, path: str, header: tuple[str, ...]
) -> list[Layout]:
    """The layouts of a table (a headerless layout never takes a table with a BIDS header)."""
    bids = header[:2] == ('index', 'name')
    return [
        lay
        for lay in layouts
        if lay.matches(template, path, None if lay.header is None else header)
        and not (lay.header is None and bids)
    ]


def _convert(layout: Layout, lines: list[str]) -> tuple[list[str], list[dict], list[str]]:
    """The columns and rows of a table after ``layout`` (and problems)."""
    problems = []
    if layout.header is None:
        names, body = list(layout.fields), lines
        raw = [line.split(None, len(names) - 1) for line in body]
    else:
        names, body = list(layout.header), lines[1:]
        raw = [line.split('\t') for line in body]
    rows = []
    for n, cells in enumerate(raw, start=1 if layout.header is None else 2):
        if len(cells) != len(names):  # a missing cell would shift the others
            problems.append(f'row {n}: {len(cells)} cells, {len(names)} columns')
            continue
        rows.append({k: _cell(v) for k, v in zip(names, cells, strict=True)})
    if layout.split_hemi:
        split = []
        for row in rows:
            left, right = row[layout.split_hemi['L']], row[layout.split_hemi['R']]
            pairs = [(left, NA)] if left == right else [(left, 'L'), (right, 'R')]
            split += [{**row, 'index': i, 'hemi': h} for i, h in pairs]
        rows = split
    columns = list(layout.columns) or names
    out = []
    for row in rows:
        new = {}
        for column in columns:
            spec = layout.columns.get(column, column)
            if isinstance(spec, str):
                new[column] = row.get(spec, NA)
            elif 'rgb' in spec:
                rgb = [row.get(c, NA) for c in spec['rgb']]
                if all(INTEGER.match(c) and 0 <= int(c) <= 255 for c in rgb):
                    new[column] = '#' + ''.join(f'{int(c):02x}' for c in rgb)
                else:
                    problems.append(f'colors {rgb} are not 0-255')
                    new[column] = NA
            else:
                value = row.get(spec['from'], NA)
                new[column] = spec['values'].get(value, value)
        out.append(new)
    return columns, _sorted(out), problems


def _identity(header: tuple[str, ...]) -> Layout:
    return Layout(id='bids', count={}, header=header, why='BIDS columns already.')


def _sidecar(path: str) -> str:
    return path.removesuffix('.tsv') + '.json'


def _json(files: dict, path: str):
    data = files.get(path)
    if data is None:
        return None
    try:
        return json.loads(data)
    except ValueError:
        return None


def _describe(files: dict, write: Write, path: str, describe: dict, code: str) -> None:
    """Write column descriptions into a table's own JSON sidecar."""
    if not describe:
        return
    side = _sidecar(path)
    data = _json(files, side) if side in files else {}
    if not isinstance(data, dict):
        return  # TF300
    new = {**data, **describe}
    if new != data or side not in files:
        write(side, dump_json(new).encode(), code)


def _gifti_rows(
    template: str,
    path: str,
    layout: Layout,
    files: dict,
    old_of: dict,
    md5s: dict,
    labels: LabelIndex,
) -> tuple[dict[str | None, list[dict]], list[Finding]]:
    """Rows of a surface atlas's table from its GIFTI files: ``{hemi or None: rows}``."""
    findings = []
    table = parse(path)
    images = []
    for other in sorted(files):
        f = parse(other)
        if f.suffix != table.suffix or f.extension != '.label.gii':
            continue
        if f.dirname == table.dirname and all(
            f.entities.get(k) == v for k, v in table.entities.items()
        ):
            images.append(f)
    by_hemi: dict[str | None, dict[str, list]] = defaultdict(dict)
    for f in images:
        old = old_of.get(f.path, f.path)
        facts, state = labels.get(f'{template}/{old}', md5s.get(old))
        if facts is None or facts.table not in labels.tables:
            code = 'M111' if state == 'stale' else 'M110'
            findings.append(Finding(code, f.path, f'Label facts {state}.'))
            continue
        by_hemi[f.entities.get('hemi')].setdefault(facts.table, []).append(f)
    if findings or not by_hemi:
        if not by_hemi and not findings:
            message = 'No GIFTI file to rebuild it from.'
            findings.append(Finding('M209', path, message))
        return {}, findings
    chosen: dict[str | None, str] = {}
    for hemi, tables in sorted(by_hemi.items(), key=lambda kv: kv[0] or ''):
        if len(tables) > 1:
            preferred = [
                tid
                for tid, fs in tables.items()
                if any(all(f.entities.get(k) == v for k, v in layout.prefer.items()) for f in fs)
            ]
            if len(preferred) != 1:
                message = f'The GIFTI files of hemi {hemi} have {len(tables)} label tables.'
                findings.append(Finding('M209', path, message))
                continue
            others = sorted(
                f.path for tid, fs in tables.items() if tid != preferred[0] for f in fs
            )
            message = (
                f'Label tables differ; the one of {layout.prefer} is used, not those of '
                f'{", ".join(others)}.'
            )
            findings.append(Finding('M210', path, message))
            chosen[hemi] = preferred[0]
        else:
            chosen[hemi] = next(iter(tables))
    if any(f.blocking for f in findings):
        return {}, findings
    rows = {
        hemi: [
            {'index': str(i), 'name': name or NA, 'color': color}
            for i, name, color in labels.tables[tid]
        ]
        for hemi, tid in chosen.items()
    }
    if len({tuple(tuple(r.items()) for r in v) for v in rows.values()}) == 1:
        return {None: next(iter(rows.values()))}, findings
    return rows, findings


def plan_tables(
    template: str,
    files: dict[str, bytes | None],
    write: Write,
    delete: Callable[[str], None],
    config: Config,
    *,
    old_of: dict[str, str],
    md5s: dict[str, str],
    labels: LabelIndex,
) -> list[Finding]:
    """T01 to T03 on the files of a template (after the renames)."""
    findings: list[Finding] = []
    layouts = config.layouts_for(template)
    used: dict[str, int] = defaultdict(int)
    sources = config.sources_for(template)
    replaced = {s.path for s in sources if s.replace}  # T02 rewrites them: not converted
    converted: set[str] = {s.path for s in sources}
    ctx = Context(tree=MappingTree(template, dict(files)), mode='strict')
    for path in sorted(files, key=str.encode):
        f = parse(path)
        data = files[path]
        if not (f.is_bids and f.suffix in SEGMENTATIONS and f.extension == '.tsv'):
            continue
        if data is None or path in replaced:
            continue
        lines = _lines(data)
        header = tuple(c.strip() for c in lines[0].split('\t')) if lines else ()
        found = _layout_for(layouts, template, path, header)
        if len(found) > 1:
            ids = ', '.join(lay.id for lay in found)
            findings.append(Finding('M209', path, f'Several layouts match: {ids}.'))
            continue
        if found:
            layout = found[0]
            used[layout.id] += 1
        elif {'index', 'name'} <= set(header) and set(header) - set(LOOKUP_COLUMNS) <= {
            k
            for s in applicable(ctx, f, f.suffix, '.json')
            for k, v in (_json(files, s.path) or {}).items()
            if isinstance(v, dict)
        }:
            layout = _identity(header)  # BIDS columns, and extra columns described
        else:
            message = f'No layout of the config converts the columns {list(header)}.'
            findings.append(Finding('M209', path, message, _proposal(template, header)))
            continue
        converted.add(path)
        if layout.rebuild == 'gifti':
            tables, problems = _gifti_rows(template, path, layout, files, old_of, md5s, labels)
            findings += problems
            if not tables:
                continue
            if None in tables:
                text = write_tsv(['index', 'name', 'color'], _sorted(tables[None]))
                write(path, text.encode(), 'T01')
            else:
                delete(path)
                for hemi, rows in sorted(tables.items()):
                    new = Name.of(path).set('hemi', hemi).path()
                    text = write_tsv(['index', 'name', 'color'], _sorted(rows))
                    write(new, text.encode(), 'T01')
                    converted.add(new)
            continue
        columns, rows, problems = _convert(layout, lines)
        if problems:
            message = f'Layout {layout.id}: ' + '; '.join(problems[:3])
            findings.append(Finding('M209', path, message))
            continue
        write(path, write_tsv(columns, rows).encode(), 'T01')
        _describe(files, write, path, layout.describe, 'T01')
    for layout in layouts:
        want = layout.count[template]
        if used[layout.id] != want:
            message = f'Converts {used[layout.id]} tables of {template}, not {want}.'
            findings.append(Finding('M108', f'tables.layouts/{layout.id}', message))
    findings += _sources(template, files, write, config)
    findings += _stale_descriptions(template, files, write, delete, converted)
    findings += _participants(template, files, write, config)
    return findings


def _stale_descriptions(
    template: str,
    files: dict,
    write: Write,
    delete: Callable[[str], None],
    converted: set[str],
) -> list[Finding]:
    """Remove descriptions of columns that no lookup table the sidecar applies to has."""
    ctx = Context(tree=MappingTree(template, files), mode='strict')
    tables = {
        p: f
        for p, f in ctx.bids_files.items()
        if f.suffix in SEGMENTATIONS and f.extension == '.tsv' and files.get(p) is not None
    }
    for side, g in sorted(ctx.bids_files.items()):
        if g.suffix not in SEGMENTATIONS or g.extension != '.json':
            continue
        covered = [
            p
            for p, f in tables.items()
            if any(s.path == side for s in applicable(ctx, f, g.suffix, '.json'))
        ]
        if not covered or not set(covered) & converted:
            continue
        columns = set()
        for p in covered:
            columns |= set(read_tsv(files[p]).columns)
        data = _json(files, side)
        if not isinstance(data, dict):
            continue
        stale = [
            k
            for k, v in data.items()
            if isinstance(v, dict) and set(v) <= set(COLUMN_FIELDS) and k not in columns
        ]
        if not stale:
            continue
        new = {k: v for k, v in data.items() if k not in stale}
        if new:
            write(side, dump_json(new).encode(), 'T01')
        else:
            delete(side)
    return []


def _sources(template: str, files: dict, write: Write, config: Config) -> list[Finding]:
    """T02: lookup tables written from their upstream source."""
    findings = []
    for source in config.sources_for(template):
        if files.get(source.path) == source.data:
            continue  # written already (planning a migrated template)
        there = source.path in files
        if there != source.replace:
            what = 'already has' if there else 'has no'
            message = f'{template} {what} {source.path} (replace: {source.replace}).'
            findings.append(Finding('M108', f'tables.sources/{source.id}', message))
            continue
        write(source.path, source.data, 'T02')
        _describe(files, write, source.path, source.describe, 'T02')
    return findings


def _participants(template: str, files: dict, write: Write, config: Config) -> list[Finding]:
    """T03: the participants table and its sidecar."""
    path = f'{template}_participants.tsv'
    data = files.get(path)
    item = config.participants_for(template)
    if data is None and item is not None and item.file:
        data = item.data  # the template has none: the table the config cites
    elif data is None:
        if item is not None:
            message = f'{path} is not a text file of the template.'
            return [Finding('M108', f'participants/{item.id}', message)]
        return []
    lines = _lines(data)
    header = tuple(c.strip() for c in lines[0].split('\t')) if lines else ()
    if header[:1] == ('participant_id',):
        return []  # converted already
    if item is not None and item.file and files.get(path) is not None:
        message = f'{path} exists: the config gives a table for templates without one.'
        return [Finding('M108', f'participants/{item.id}', message)]
    if item is None:
        message = f'No participants entry of the config converts the columns {list(header)}.'
        return [Finding('M209', path, message)]
    if header != item.header:
        message = f'The columns are {list(header)}, not {list(item.header)}.'
        return [Finding('M108', f'participants/{item.id}', message)]
    rows: dict[str, dict] = {}
    counts: dict[str, int] = defaultdict(int)
    unset = set(item.set)
    for line in lines[1:]:
        cells = [_cell(c) for c in line.split('\t')]
        old = dict(zip(header, cells, strict=False))
        row = {new: old.get(src, NA) for new, src in item.columns.items()}
        row.update(item.set.get(row['source_id'], {}))
        unset.discard(row['source_id'])
        pid = 'sub-' + re.sub(r'[^A-Za-z0-9]', '', row['source_id'])
        counts[pid] += 1
        if pid in rows and (rows[pid] != row or not item.repeats):
            message = f'Repeated participant_id {pid}' + (
                ' (rows that differ).' if item.repeats else '.'
            )
            return [Finding('M209', path, message)]
        rows[pid] = row
    if unset:
        message = f'set: no participant {", ".join(sorted(unset))}.'
        return [Finding('M108', f'participants/{item.id}', message)]
    columns = ['participant_id', *item.columns, *([item.repeats] if item.repeats else [])]
    rows = [
        {'participant_id': pid, **row, **({item.repeats: counts[pid]} if item.repeats else {})}
        for pid, row in rows.items()
    ]
    write(path, write_tsv(columns, rows).encode(), 'T03')
    sidecar = {**PARTICIPANT_COLUMNS, **item.describe}
    side = path.removesuffix('.tsv') + '.json'
    write(side, dump_json({c: sidecar[c] for c in columns}).encode(), 'T03')
    return []


def _indices(data: bytes) -> set[int]:
    table = read_tsv(data)
    return {int(v) for v in table.column('index') if INTEGER.match(v)}


def check_labels(
    template: str,
    files: dict[str, bytes | None],
    *,
    old_of: dict[str, str],
    md5s: dict[str, str],
    labels: LabelIndex,
    headers: HeaderIndex,
) -> list[Finding]:
    """Check every lookup table against the label values (or volumes) of its images."""
    findings: list[Finding] = []
    ctx = Context(tree=MappingTree(template, files), mode='strict')
    seen: dict[str, set[int]] = defaultdict(set)
    partial: set[str] = set()
    for path, f in sorted(ctx.bids_files.items()):
        if f.suffix not in SEGMENTATIONS:
            continue
        volume = f.extension in VOLUMES
        if not (volume or (f.suffix == 'dseg' and f.extension == '.label.gii')):
            continue
        if f.suffix == 'probseg' and 'label' in f.entities:
            continue
        table = lookup_for(ctx, f)
        if table is None:
            if volume:
                message = 'No lookup table applies (T02 from its upstream source, or TODO).'
                findings.append(Finding('M202', path, message))
            continue
        data = files.get(table.path)
        if data is None:
            continue
        indices = _indices(data)
        old = old_of.get(path, path)
        key = f'{template}/{old}'
        if f.suffix == 'probseg':
            header, state = headers.get(key, md5s.get(old))
            if header is None:
                code = 'M111' if state == 'stale' else 'M110'
                findings.append(Finding(code, path, f'Header facts {state}.'))
                continue
            want = set(range(1, header.volumes + 1))
            if indices != want:
                message = (
                    f'{table.path} numbers {len(indices)} rows; the image has '
                    f'{header.volumes} volumes (index 1 to {header.volumes}).'
                )
                findings.append(Finding('M206', path, message))
            continue
        facts, state = labels.get(key, md5s.get(old))
        if facts is None:
            code = 'M111' if state == 'stale' else 'M110'
            findings.append(Finding(code, path, f'Label facts {state}.'))
            partial.add(table.path)
            continue
        if facts.values is None:
            message = (
                f'Values are not integers (up to {facts.rounding:.3g} from one): not '
                'a segmentation, or labels stored with a scale factor.'
            )
            findings.append(Finding('M208', path, message))
            partial.add(table.path)
            continue
        if facts.rounding > NUMERIC:
            message = f'Stored with a scale factor (values up to {facts.rounding:.3g} off).'
            findings.append(Finding('M208', path, message))
        seen[table.path] |= facts.values
        unlabeled = sorted(v for v in facts.values if v > 0 and v not in indices)
        if unlabeled:
            shown = ', '.join(map(str, unlabeled[:8])) + (', ...' if len(unlabeled) > 8 else '')
            message = f'{len(unlabeled)} label values without a row in {table.path}: {shown}.'
            findings.append(Finding('M206', path, message))
    for table, values in sorted(seen.items()):
        if table in partial:
            continue
        empty = sorted(i for i in _indices(files[table]) if i > 0 and i not in values)
        if empty:
            shown = ', '.join(map(str, empty[:8])) + (', ...' if len(empty) > 8 else '')
            rows = '1 row labels' if len(empty) == 1 else f'{len(empty)} rows label'
            message = f'{rows} no voxel or vertex of its images: {shown}.'
            findings.append(Finding('M207', table, message))
    return findings
