"""The scripts of a template (``scripts/``): kept as they are, with the old names they use.

A migration leaves ``scripts/`` as it is: its files tell how the 1.x files were made, and
write 1.x names. :func:`scan_scripts` finds, in each line of them, what refers to files that
the migration renames or removes; plan.md and pr.md list it. It finds three kinds of text:

* a **name**: the name of such a file, as literal text;
* a **pattern**: a name with placeholders (``{...}``, ``%s``, ``$var``, ``${var}``, ``*``)
  that matches the old name of a renamed file and not its new name, or the old name of a
  removed file and no name of the result;
* a **piece**: an entity, suffix or extension of the old name of a renamed file that no name
  of the result has (``atlas-v3``, ``dparc``).

A name that a script puts together in other ways (strings joined at run time, variables
alone) is not found.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from .names import NamePlan
from .snapshot import NA, Snapshot

SCRIPTS = 'scripts/'

NAME, PATTERN, PIECE = 'name', 'pattern', 'piece'

_HOLE = (
    r'\{[^{}]*\}'  # format fields and f-string expressions
    r'|\$\{[^{}]*\}|\$\w+'  # shell variables
    r'|%\([^)]*\)[sdi]|%[-+0# ]*\d*(?:\.\d+)?[sdif]'  # printf-style fields
    r'|\*'  # globs
)
_SEP = r'[\s\'"`/,;()=\[\]<>|&]'
_TOKEN = re.compile(
    rf'(?P<hole>{_HOLE})|(?P<sep>{_SEP})|(?P<text>[^\s\'"`/,;()=\[\]<>|&{{$%*]+|.)'
)
"""A placeholder, a separator, or a run of literal text (a lone ``{``, ``$`` or ``%`` too)."""


@dataclass(frozen=True)
class Mention:
    """Text of a script that refers to files the migration renames or removes."""

    line: int
    old: str
    """The text, as the script writes it: a file name (no directory), a pattern or a piece."""
    new: str
    """A name: its new name, or ``n/a`` when the migration removes the file. A piece: what
    the renames make of it (``n/a`` when a new name has no entity with its key). A pattern:
    empty."""
    kind: str = NAME
    names: tuple[tuple[str, str], ...] = ()
    """A pattern or a piece: the old names it matches or is part of, with their new names
    (``n/a`` for removed files)."""


def _changed_paths(names: NamePlan, deleted: Collection[str]) -> dict[str, str]:
    """Old path -> new path, or ``n/a``."""
    old_of = {new: old for old, new in names.renames.items()}
    changed = dict(names.renames)
    changed.update(dict.fromkeys(names.removed, NA))
    changed.update(dict.fromkeys((old_of.get(p, p) for p in deleted), NA))
    return changed


def _changed(changed: dict[str, str]) -> dict[str, str]:
    """Old file name (no directory) -> new file name, or ``n/a``."""
    out: dict[str, str] = {}
    for old, new in sorted(changed.items()):
        name = PurePosixPath(old).name
        new = new if new == NA else PurePosixPath(new).name
        out[name] = new if name not in out or out[name] == new else f'{out[name]} or {new}'
    return out


def _tokens(name: str) -> tuple[list[str], str | None, str]:
    """Entities, suffix and extension of a file name.

    >>> _tokens('tpl-X_hemi-L_desc-cortex_dparc.label.gii')
    (['tpl-X', 'hemi-L', 'desc-cortex'], 'dparc', '.label.gii')
    >>> _tokens('tpl-X_atlas-Y_scale-1_desc-k2.label.gii')
    (['tpl-X', 'atlas-Y', 'scale-1', 'desc-k2'], None, '.label.gii')
    """
    stem, dot, ext = name.partition('.')
    parts = stem.split('_')
    suffix = parts[-1] if len(parts) > 1 and '-' not in parts[-1] else None
    return [p for p in parts if '-' in p], suffix, f'.{ext}' if dot else ''


def _pieces(pairs: set[tuple[str, str]], kept: set[str]) -> dict[str, tuple[str, re.Pattern]]:
    """Piece -> (what the renames make of it, its pattern), for pieces of no kept name."""
    kept_tokens: set[str | None] = set()
    for name in kept:
        entities, suffix, ext = _tokens(name)
        kept_tokens.update((*entities, suffix, ext))
    found: dict[str, set[str]] = {}
    patterns: dict[str, str] = {}
    for old, new in pairs:
        if new == NA or not old.startswith('tpl-'):
            continue
        (entities, suffix, ext), (new_entities, new_suffix, new_ext) = _tokens(old), _tokens(new)
        by_key = {e.split('-', 1)[0]: e for e in new_entities}
        for entity in entities:
            if entity not in new_entities:
                found.setdefault(entity, set()).add(by_key.get(entity.split('-', 1)[0], NA))
                patterns[entity] = rf'(?<![A-Za-z0-9]){re.escape(entity)}(?![A-Za-z0-9])'
        if suffix and suffix != new_suffix:
            found.setdefault(suffix, set()).add(new_suffix or NA)
            patterns[suffix] = rf'(?<=_){re.escape(suffix)}(?![A-Za-z0-9])'
        if ext != new_ext:
            found.setdefault(ext, set()).add(new_ext or NA)
            patterns[ext] = rf'{re.escape(ext)}(?![A-Za-z0-9])'
    return {
        piece: (' or '.join(sorted(news)), re.compile(patterns[piece]))
        for piece, news in sorted(found.items())
        if piece not in kept_tokens
    }


def _segments(line: str) -> Iterator[tuple[int, int, re.Pattern]]:
    """Runs of a line between separators that hold a placeholder: start, end, and a pattern
    of the file names they match (placeholders match any text but ``/``).

    >>> [(s, e, p.pattern) for s, e, p in _segments("f'../tpl-X_res-{res}_T1w.nii.gz'")]
    [(5, 31, 'tpl\\\\-X_res\\\\-[^/]+_T1w\\\\.nii\\\\.gz')]
    """
    start, parts, text = 0, [], ''
    for token in (*_TOKEN.finditer(line), None):
        if token is None or token.lastgroup == 'sep':
            end = token.start() if token else len(line)
            # A placeholder, and literal text shaped like part of a file name
            if '[^/]+' in parts and re.search(r'[A-Za-z0-9][_.]|[_.][A-Za-z0-9]', text):
                yield start, end, re.compile(''.join(parts))
            start, parts, text = (token.end() if token else end), [], ''
        elif token.lastgroup == 'hole':
            if not parts or parts[-1] != '[^/]+':
                parts.append('[^/]+')
            text += '\0'
        else:
            parts.append(re.escape(token.group()))
            text += token.group()


def scan_scripts(
    snapshot: Snapshot, names: NamePlan, deleted: Collection[str] = ()
) -> dict[str, list[Mention] | None]:
    """Every file of ``scripts/``, with the text that refers to changed files.

    ``deleted`` are paths the content plan deletes (stale generated files). A file whose
    content the snapshot does not hold (annexed) maps to ``None``.
    """
    paths = _changed_paths(names, deleted)
    changed = _changed(paths)
    pairs = {
        (PurePosixPath(old).name, new if new == NA else PurePosixPath(new).name)
        for old, new in paths.items()
    }
    gone = set(deleted)
    kept = {
        PurePosixPath(new).name
        for new in names.new_paths(snapshot.entries).values()
        if new not in gone
    }
    literal = (
        re.compile(
            r'(?<![\w.-])('
            + '|'.join(re.escape(n) for n in sorted(changed, key=len, reverse=True))
            + r')(?![\w.-])'
        )
        if changed
        else None
    )
    pieces: dict[str, tuple[str, re.Pattern]] | None = None
    out: dict[str, list[Mention] | None] = {}
    for path in sorted(p for p in snapshot.entries if p.startswith(SCRIPTS)):
        data = snapshot.entries[path].content
        if data is None:
            out[path] = None
            continue
        if pieces is None:
            pieces = _pieces(pairs, kept) if changed else {}
        mentions = []
        lines = data.decode('utf-8', 'replace').splitlines() if changed else []
        for number, line in enumerate(lines, start=1):
            mentions += _scan_line(number, line, literal, changed, pairs, kept, pieces)
        out[path] = mentions
    return out


def _scan_line(
    number: int,
    line: str,
    literal: re.Pattern | None,
    changed: dict[str, str],
    pairs: set[tuple[str, str]],
    kept: set[str],
    pieces: dict[str, tuple[str, re.Pattern]],
) -> list[Mention]:
    """The mentions of one line, in the order the line has them (each text once)."""
    found: dict[tuple[str, str], tuple[int, Mention]] = {}
    taken: list[tuple[int, int]] = []
    for match in literal.finditer(line) if literal else ():
        name = match.group(1)
        found.setdefault((NAME, name), (match.start(1), Mention(number, name, changed[name])))
        taken.append(match.span(1))
    for start, end, pattern in _segments(line):
        keeps = any(pattern.fullmatch(name) for name in kept)
        built = tuple(
            sorted(
                (old, new)
                for old, new in pairs
                if pattern.fullmatch(old)
                and (not keeps if new == NA else not pattern.fullmatch(new))
            )
        )
        if built:
            text = line[start:end]
            found.setdefault((PATTERN, text), (start, Mention(number, text, '', PATTERN, built)))
            taken.append((start, end))
    for piece, (new, pattern) in pieces.items():
        for match in pattern.finditer(line):
            if any(s <= match.start() and match.end() <= e for s, e in taken):
                continue
            names = tuple(sorted((o, n) for o, n in pairs if n != NA and piece in _parts(o)))
            found.setdefault(
                (PIECE, piece), (match.start(), Mention(number, piece, new, PIECE, names))
            )
    return [m for _, m in sorted(found.values(), key=lambda x: x[0])]


def _parts(name: str) -> set[str | None]:
    entities, suffix, ext = _tokens(name)
    return {*entities, suffix, ext}
