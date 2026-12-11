"""The ``res`` key of every volume of a template in TemplateFlow 2.0 (R11, R12, R16, R19).

A volume keeps its key when its grid is the grid of its block: the template's block with
its cohort's fields over it, compared as TF701 compares them. A block that no file of its
key matches is rebuilt from those files, when most of them share one grid (the block was
wrong, not the files). Every other volume, with or without ``res``, takes the key of the
block its grid matches, or a new key: its voxel size when that is an integer, isotropic and
free (policy ``res_key: zoom``; such keys are given first), otherwise the smallest free
index. Files of different cohorts whose grids differ only in their origin share a new key
(each cohort keeps its own origin).

The keys of the description change with the file names: ``01`` becomes ``1`` (R16), and a
key that is not an index (``iso4mm``) follows the zoom policy (R11).
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field

from ..naming import VOLUME_EXTENSIONS, parse
from ..validate.content import effective_grid, grid_mismatch
from .findings import Finding
from .headers import HeaderIndex
from .snapshot import Snapshot

#: Why a file's ``res`` changes
RULES = {
    'R11': 'A key that is not an index (res-iso4mm) follows the zoom policy (res-4).',
    'R12': 'A volume without res takes the key of the block its grid matches, or a new key.',
    'R16': 'Index keys are not zero-padded: res-01 becomes res-1.',
    'R19': 'A volume off the grid of its block takes the key of its grid, or a new key.',
}


@dataclass(frozen=True, order=True)
class Grid:
    """The grid of a volume, as a ``res`` block describes it."""

    zooms: tuple[float, ...]
    shape: tuple[int, ...]
    origin: tuple[float, ...]

    @classmethod
    def of(cls, header) -> Grid | None:
        if header is None or header.zooms is None or header.origin is None:
            return None
        return cls(
            zooms=tuple(round(float(z), 6) for z in header.zooms[:3]),
            shape=tuple(int(n) for n in header.shape[:3]),
            origin=tuple(round(float(o), 4) for o in header.origin[:3]),
        )

    def as_dict(self) -> dict:
        return {'zooms': list(self.zooms), 'shape': list(self.shape), 'origin': list(self.origin)}

    def matches(self, block: dict | None) -> bool:
        return bool(block) and not grid_mismatch(block, self.as_dict())

    @property
    def frame(self) -> tuple:
        """Zooms and shape: what files of different cohorts share under one key."""
        return self.zooms, self.shape


def size_key(zooms) -> str | None:
    """The voxel size as a key, when it is an integer and isotropic.

    >>> size_key((2.0, 2.0, 2.0)), size_key((0.5, 0.5, 0.5)), size_key((1.0, 1.0, 2.0))
    ('2', None, None)
    """
    first = float(zooms[0])
    if all(float(z) == first for z in zooms) and first.is_integer() and first >= 1:
        return str(int(first))
    return None


def zoom_key(zooms, taken) -> str:
    """A new key: the voxel size when integer, isotropic and free, else the smallest free index.

    >>> zoom_key((2.0, 2.0, 2.0), {'1'}), zoom_key((2.0, 2.0, 2.0), {'1', '2'})
    ('2', '3')
    >>> zoom_key((0.5, 0.5, 0.5), set()), zoom_key((1.0, 1.0, 2.0), {'1'})
    ('1', '2')
    """
    key = size_key(zooms)
    if key is not None and key not in taken:
        return key
    index = 1
    while str(index) in taken:
        index += 1
    return str(index)


def unpad(value: str) -> str:
    return value.lstrip('0') or '0'


@dataclass
class Block:
    """A ``res`` block of the result: its grid, per cohort (``None``: the template's)."""

    key: str
    status: str
    """``kept`` (described and matched), ``rebuilt`` (from its files) or ``new``."""
    grids: dict[str | None, Grid] = field(default_factory=dict)


@dataclass
class ResPlan:
    """The ``res`` keys of a template's files after the migration."""

    keys: dict[str, str] = field(default_factory=dict)
    """New key of each file that has or takes a ``res`` (paths relative to the template)."""
    rules: dict[str, str] = field(default_factory=dict)
    """Why a file's key changed: R11, R12, R16, R19, or ``res_assign`` (the config)."""
    keymap: dict[str, str] = field(default_factory=dict)
    """Keys of the description and of file names: old key -> new key."""
    blocks: dict[str, Block] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)


def description_of(snapshot: Snapshot) -> dict:
    entry = snapshot.entries.get('template_description.json')
    try:
        data = json.loads(entry.content) if entry and entry.content else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def plan_res(
    snapshot: Snapshot,
    headers: HeaderIndex,
    assign: dict[str, str] | None = None,
    skip: Collection[str] = (),
) -> ResPlan:
    """Decide the ``res`` key of every file of ``snapshot``.

    ``assign`` pins the key of some files (the config's ``res_assign``, paths relative to the
    template), for files whose grid is known to be wrong or whose key is ambiguous. ``skip``
    lists the files that a decision of the config removes: their grids make no block.
    """
    assign = dict(assign or {})
    plan = ResPlan()
    desc = description_of(snapshot)
    declared = desc.get('res') if isinstance(desc.get('res'), dict) else {}

    # Keys of the description and of file names (R16, then R11)
    parsed = {path: parse(path) for path in snapshot.entries}
    named = {
        f.entities['res']
        for path, f in parsed.items()
        if f.is_bids and 'res' in f.entities and path not in skip
    }
    taken: set[str] = set()
    for key in sorted(set(declared) | named, key=lambda k: (not k.isdigit(), k)):
        if key.isdigit():
            new = unpad(key)
            plan.keymap[key] = new
            taken.add(new)
    # Two described keys that become one (01 and 1); a file name may pad a key differently
    collisions = Counter(new for old, new in plan.keymap.items() if old in declared)
    for new, n in sorted(collisions.items()):
        if n > 1:
            olds = sorted(old for old, nn in plan.keymap.items() if nn == new and old in declared)
            message = f'res keys {", ".join(olds)} collide.'
            plan.findings.append(Finding('M109', 'template_description.json', message))
    for key in sorted(k for k in set(declared) | named if not k.isdigit()):
        zooms = (declared.get(key) or {}).get('zooms')
        new = zoom_key(zooms, taken) if zooms else zoom_key((0,), taken)
        plan.keymap[key] = new
        taken.add(new)

    # The grid of each volume
    volumes: dict[str, tuple] = {}
    for path, f in sorted(parsed.items()):
        if not f.is_bids or f.extension not in VOLUME_EXTENSIONS or path in skip:
            continue
        entry = snapshot.entries[path]
        header, state = headers.get(f'{snapshot.name}/{path}', entry.md5)
        grid = Grid.of(header)
        if grid is None:
            code = 'M111' if state == 'stale' else 'M110'
            what = 'stale (the file changed)' if state == 'stale' else 'missing'
            plan.findings.append(Finding(code, path, f'Header facts {what}.'))
        volumes[path] = (f, f.entities.get('cohort'), grid)

    def described(key_old: str, cohort: str | None) -> dict | None:
        return effective_grid(desc, key_old, cohort) if key_old in declared else None

    old_of = {new: old for old, new in plan.keymap.items() if old in declared}

    # Files with a res: does their block hold, or is it rebuilt from them?
    groups: dict[tuple[str, str | None], list[str]] = defaultdict(list)
    for path, (f, cohort, grid) in volumes.items():
        if 'res' in f.entities and path not in assign and grid is not None:
            groups[(plan.keymap[f.entities['res']], cohort)].append(path)
    group_grid: dict[tuple[str, str | None], Grid] = {}
    leftover: list[str] = []
    for (key, cohort), paths in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] or '')):
        block = described(old_of.get(key, ''), cohort)
        grids = {p: volumes[p][2] for p in paths}
        on_block = [p for p, g in grids.items() if g.matches(block)]
        if on_block:
            grid = grids[on_block[0]]
            status = 'kept'
        else:
            counts = Counter(grids.values()).most_common()
            if len(counts) > 1 and counts[0][1] == counts[1][1]:
                for p in paths:
                    plan.findings.append(
                        Finding('M109', p, f'res-{key}: no grid is shared by most of its files.')
                    )
                continue
            grid = counts[0][0]
            status = 'rebuilt' if block else 'new'
        group_grid[(key, cohort)] = grid
        plan.blocks.setdefault(key, Block(key, status)).grids[cohort] = grid
        if status == 'rebuilt':
            plan.blocks[key].status = 'rebuilt'
        for p, g in grids.items():
            if g == grid or (status == 'kept' and g.matches(block)):
                plan.keys[p] = key
                old = volumes[p][0].entities['res']
                if old != key:
                    plan.rules[p] = 'R16' if old.isdigit() else 'R11'
            else:
                leftover.append(p)

    def grid_for(key: str, cohort: str | None) -> dict | None:
        if (key, cohort) in group_grid:
            return group_grid[(key, cohort)].as_dict()
        if key in old_of:
            return described(old_of[key], cohort)
        if (key, None) in group_grid:
            return group_grid[(key, None)].as_dict()
        return None

    # Files without res, and files off their block: an existing key, or a new one
    pending = sorted(
        leftover
        + [p for p, (f, _, g) in volumes.items() if 'res' not in f.entities and g is not None]
    )
    keys_now = sorted(set(plan.keymap.values()) | {k for k, _ in group_grid}, key=int)
    unmatched: list[str] = []
    for p in pending:
        f, cohort, grid = volumes[p]
        if p in assign:
            continue
        candidates = [key for key in keys_now if grid.matches(grid_for(key, cohort))]
        if not candidates and cohort is not None:
            # A new key whose files are in other cohorts only: this cohort joins it when only
            # the origin differs, as cohorts share a new key
            candidates = [
                key
                for key in keys_now
                if key not in old_of
                and (key, None) not in group_grid
                and (key, cohort) not in group_grid
                and {g.frame for (k, _), g in group_grid.items() if k == key} == {grid.frame}
            ]
            if len(candidates) == 1:
                group_grid[(candidates[0], cohort)] = grid
                plan.blocks[candidates[0]].grids[cohort] = grid
        if len(candidates) == 1:
            plan.keys[p] = candidates[0]
            plan.rules[p] = 'R19' if 'res' in f.entities else 'R12'
        elif candidates:
            plan.findings.append(
                Finding('M109', p, f'Its grid matches res-{", res-".join(candidates)}.')
            )
        else:
            unmatched.append(p)

    # New keys: one per grid; cohorts share a key when only their origins differ
    classes: dict[tuple, dict[str | None, Grid]] = {}
    members: dict[tuple, list[str]] = defaultdict(list)
    for p in unmatched:
        _, cohort, grid = volumes[p]
        if cohort is None:
            ident = (grid.frame, grid.origin)
        else:
            rank = 0
            while True:
                ident = (grid.frame, rank)
                seen = classes.get(ident, {}).get(cohort)
                if seen is None or seen == grid:
                    break
                rank += 1
        classes.setdefault(ident, {})[cohort] = grid
        members[ident].append(p)
    taken = set(keys_now)
    order = sorted(classes, key=lambda i: (max(i[0][0]), i[0], str(i[1])))
    chosen = {}
    for ident in order:  # Voxel sizes first, so that no index takes one
        key = size_key(ident[0][0])
        if key is not None and key not in taken:
            chosen[ident] = key
            taken.add(key)
    for ident in order:
        if ident not in chosen:
            chosen[ident] = zoom_key(ident[0][0], taken)
            taken.add(chosen[ident])
    for ident in order:
        key = chosen[ident]
        plan.blocks[key] = Block(key, 'new', dict(classes[ident]))
        for p in members[ident]:
            plan.keys[p] = key
            plan.rules[p] = 'R19' if 'res' in volumes[p][0].entities else 'R12'

    for p, key in assign.items():
        if p not in snapshot.entries:
            plan.findings.append(Finding('M108', p, 'res_assign names a file that is not here.'))
            continue
        plan.keys[p] = key
        plan.rules[p] = 'res_assign'

    # Files that are not volumes follow the volume they describe, or the keymap
    by_stem = defaultdict(list)
    for p, (f, _, _) in volumes.items():
        by_stem[(f.dirname, f.suffix, tuple(sorted(f.entities.items())))].append(p)
    for path, f in sorted(parsed.items()):
        if not f.is_bids or 'res' not in f.entities or path in volumes or path in skip:
            continue
        twins = by_stem.get((f.dirname, f.suffix, tuple(sorted(f.entities.items()))), [])
        if len(twins) == 1 and twins[0] in plan.keys:
            plan.keys[path] = plan.keys[twins[0]]
            plan.rules[path] = plan.rules.get(twins[0], '')
        else:
            plan.keys[path] = plan.keymap[f.entities['res']]
            if plan.keys[path] != f.entities['res']:
                plan.rules[path] = 'R16' if f.entities['res'].isdigit() else 'R11'
        if not plan.rules.get(path):
            plan.rules.pop(path, None)
    return plan
