"""Read and write BIDS TSV files, keeping note of formatting problems."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

NA = 'n/a'


@dataclass
class Table:
    columns: list[str]
    rows: list[dict[str, str]]
    problems: list[str] = field(default_factory=list)
    """Formatting problems (encoding, line endings, separators, empty cells)."""

    def column(self, name: str) -> list[str]:
        return [row.get(name, NA) for row in self.rows]


def read_tsv(data: bytes | str) -> Table:
    """Parse a TSV file, collecting the problems BIDS forbids.

    >>> t = read_tsv('index\\tname\\n1\\tGM\\n2\\t\\n')
    >>> t.rows[1], t.problems
    ({'index': '2', 'name': ''}, ['row 3: empty cells (use n/a)'])
    >>> read_tsv(b'index,name\\r\\n1,GM\\r\\n').problems
    ['Windows (CRLF) line endings', 'a single column whose name has commas (comma-separated?)']
    """
    problems: list[str] = []
    if isinstance(data, bytes):
        if data.startswith(b'\xef\xbb\xbf'):
            problems.append('byte-order mark (BOM) at the start')
            data = data[3:]
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            problems.append('not UTF-8')
            text = data.decode('latin-1')
    else:
        text = data.lstrip('﻿')
    if '\r\n' in text:
        problems.append('Windows (CRLF) line endings')
        text = text.replace('\r\n', '\n')
    lines = text.split('\n')
    if lines and lines[-1] == '':
        lines = lines[:-1]
    if not lines:
        return Table([], [], problems + ['empty file'])
    columns = lines[0].split('\t')
    if any(c != c.strip() for c in columns):
        problems.append('spaces around column names')
        columns = [c.strip() for c in columns]
    if len(columns) == 1 and ',' in columns[0]:
        problems.append('a single column whose name has commas (comma-separated?)')
    if len(set(columns)) != len(columns):
        problems.append('repeated column names')
    rows = []
    for n, line in enumerate(lines[1:], start=2):
        if not line.strip():
            problems.append(f'row {n}: blank line')
            continue
        cells = line.split('\t')
        if len(cells) != len(columns):
            problems.append(f'row {n}: {len(cells)} cells, {len(columns)} columns')
        if any(c == '' for c in cells):
            problems.append(f'row {n}: empty cells (use n/a)')
        rows.append(dict(zip(columns, cells, strict=False)))
    return Table(columns, rows, problems)


def write_tsv(columns: list[str], rows: list[dict]) -> str:
    """Write a TSV file (LF line endings, ``n/a`` for missing values, JSON for lists).

    >>> print(write_tsv(['a', 'b'], [{'a': 1, 'b': ['x', 'y']}, {'a': None}]), end='')
    a	b
    1	["x", "y"]
    n/a	n/a
    """

    def cell(value) -> str:
        if value is None or value == '':
            return NA
        if isinstance(value, (list, dict)):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).replace('\t', ' ').replace('\n', ' ')

    lines = ['\t'.join(columns)]
    lines += ['\t'.join(cell(row.get(c)) for c in columns) for row in rows]
    return '\n'.join(lines) + '\n'


def json_cell(value: str):
    """Decode a cell holding a JSON array (or a plain string)."""
    if value in (None, '', NA):
        return None
    if value.startswith('[') or value.startswith('{'):
        return json.loads(value)
    return value


def dump_json(data) -> str:
    """JSON as TemplateFlow writes it (2-space indent, UTF-8, final newline)."""
    return json.dumps(data, indent=2, ensure_ascii=False) + '\n'
