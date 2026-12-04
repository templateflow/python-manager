"""A template's renames table (``.renames.tsv``): merged with new rows, checked as the
template action reads it (``read_renames`` in templateflow/actions-template).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from .snapshot import NA

HEADER = 'old_path\tnew_path'
KEYWORDS = (NA, 'purge')
#: A path that may be written in .renames.tsv: relative, no empty, dot or hidden parts
VALID_PATH = re.compile(r'^[A-Za-z0-9_+-][A-Za-z0-9_.+-]*(/[A-Za-z0-9_+-][A-Za-z0-9_.+-]*)*$')


def _order(row: tuple[str, str]) -> bytes:
    return f'{row[0]}\t{row[1]}'.encode()


def merge_fragment(
    existing: Iterable[tuple[str, str]], new: Mapping[str, str]
) -> list[tuple[str, str]]:
    """The rows of ``.renames.tsv`` after adding ``new`` (old path -> new path or ``n/a``).

    Existing rows are kept, and those pointing at a file that moves now follow it, so that
    no row points at an old name (A -> B and B -> C give A -> C and B -> C). Rows are sorted
    as ``LC_ALL=C sort`` sorts them.

    >>> merge_fragment([('a', 'b')], {'b': 'c', 'x': 'n/a'})
    [('a', 'c'), ('b', 'c'), ('x', 'n/a')]
    """
    rows = {}
    for old, target in existing:
        rows[old] = new.get(target, target) if target not in KEYWORDS else target
    for old, target in new.items():
        if old in rows:
            raise ValueError(f'{old} is already an old name of the renames table.')
        rows[old] = target
    return sorted(rows.items(), key=_order)


def dump_fragment(rows: Iterable[tuple[str, str]]) -> str:
    return HEADER + '\n' + ''.join(f'{old}\t{new}\n' for old, new in rows)


def check_fragment(text: str, paths: Iterable[str]) -> list[str]:
    """The problems the template action would find in a ``.renames.tsv`` of a tree.

    >>> check_fragment('old_path\\tnew_path\\na\\tb\\nb\\tn/a\\n', ['b'])
    ["3: 'b' is still in the template"]
    """
    files = set(paths)
    lines = text.split('\n')
    if lines[-1] == '':
        lines.pop()
    if not lines or lines[0].rstrip('\r') != HEADER:
        return ["1: the header must be 'old_path<TAB>new_path'"]
    problems, seen = [], set()
    for n, line in enumerate(lines[1:], start=2):
        line = line.rstrip('\r')
        if not line:
            continue
        cells = line.split('\t')
        if len(cells) != 2 or not all(cells):
            problems.append(f'{n}: expected two tab-separated columns')
            continue
        old, new = cells
        if not VALID_PATH.match(old):
            problems.append(f"{n}: invalid old_path '{old}'")
        elif old in seen:
            problems.append(f"{n}: '{old}' is listed twice")
        elif old in files:
            problems.append(f"{n}: '{old}' is still in the template")
        seen.add(old)
        if new not in KEYWORDS and new not in files:
            problems.append(f"{n}: '{new}' is not a file of the template")
    return problems
