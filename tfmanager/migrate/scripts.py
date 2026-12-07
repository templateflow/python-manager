"""The scripts of a template (``scripts/``): kept as they are, with the old names they use.

A migration leaves ``scripts/`` as it is: its files tell how the 1.x files were made, and
write 1.x names. :func:`scan_scripts` finds, in each of them, the names of files that the
migration renames or removes, as literal text; plan.md and pr.md list them. Names that a
script builds when it runs (f-strings, placeholders) are not checked.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import PurePosixPath

from .names import NamePlan
from .snapshot import NA, Snapshot

SCRIPTS = 'scripts/'


@dataclass(frozen=True)
class Mention:
    """A file name a script contains, and what the migration makes of that file."""

    line: int
    old: str
    """The file name, as the script writes it (no directory)."""
    new: str
    """Its new name, or ``n/a`` when the migration removes the file."""


def _changed(names: NamePlan, deleted: Collection[str]) -> dict[str, str]:
    """Old file name (no directory) -> new file name, or ``n/a``."""
    old_of = {new: old for old, new in names.renames.items()}
    changed = {old: PurePosixPath(new).name for old, new in names.renames.items()}
    changed.update(dict.fromkeys(names.removed, NA))
    changed.update(dict.fromkeys((old_of.get(p, p) for p in deleted), NA))
    out: dict[str, str] = {}
    for old, new in sorted(changed.items()):
        name = PurePosixPath(old).name
        out[name] = new if name not in out or out[name] == new else f'{out[name]} or {new}'
    return out


def scan_scripts(
    snapshot: Snapshot, names: NamePlan, deleted: Collection[str] = ()
) -> dict[str, list[Mention] | None]:
    """Every file of ``scripts/``, with the changed file names it contains.

    ``deleted`` are paths the content plan deletes (stale generated files). A file whose
    content the snapshot does not hold (annexed) maps to ``None``.
    """
    changed = _changed(names, deleted)
    pattern = (
        re.compile(
            r'(?<![\w.-])('
            + '|'.join(re.escape(n) for n in sorted(changed, key=len, reverse=True))
            + r')(?![\w.-])'
        )
        if changed
        else None
    )
    out: dict[str, list[Mention] | None] = {}
    for path in sorted(p for p in snapshot.entries if p.startswith(SCRIPTS)):
        data = snapshot.entries[path].content
        if data is None:
            out[path] = None
            continue
        mentions = []
        lines = data.decode('utf-8', 'replace').splitlines() if pattern else []
        for number, line in enumerate(lines, start=1):
            for name in dict.fromkeys(m.group(1) for m in pattern.finditer(line)):
                mentions.append(Mention(number, name, changed[name]))
        out[path] = mentions
    return out
