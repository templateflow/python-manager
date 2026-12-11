"""The names of a template's files in TemplateFlow 2.0: rules R01 to R21, then R99.

Each file goes through the config's decisions about its template (``renames``), then the
rules in order; R99 writes the entities in the order of the rule set. Rules only match
names of the Archive before 2.0, so planning a migrated template renames nothing.

The result is checked: the new names must pass the naming checks of ``tfmgr validate`` in
strict mode (M101), be unique (M103, M104), not reuse an old name of the renames table
(M105) nor a name the legacy skeleton leaves out (M106), and stay in their directory (M107).
A decision of the config must match old names only (M113). A renamed file that would take
the name of a file with the same bytes (a copy kept for an older name) merges into it (R22).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace

from ..naming import VOLUME_EXTENSIONS, FileName, parse, serialize
from ..ruleset import load_ruleset
from ..tree import MappingTree
from ..validate import validate_template
from ..validate.names import SAMPLING
from .config import Config, Rename, proposal
from .findings import Finding
from .headers import HeaderIndex
from .res import ResPlan, plan_res
from .snapshot import NA, Snapshot

#: Paths only clients of TemplateFlow 2.0 know (``build-skeletons.py`` of the Archive
#: leaves them out of the legacy skeleton), relative to the template
V2_ONLY = (
    re.compile(r'^(.+/)?docs/'),
    re.compile(r'^tpl-[^/]+_(atlases|cohorts)\.tsv$'),
    re.compile(r'^atlas-[^/]+_description\.json$'),
)
TISSUES = ('CSF', 'GM', 'WM')
INDEXES = ('cohort', 'scale', 'inv')


class Conflict(Exception):
    """A rule that cannot apply to a name (M102, M112, M114)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Name:
    """A file name being renamed: its directory, entities (in order), suffix and extension."""

    dirname: str
    entities: tuple[tuple[str, str], ...]
    suffix: str | None
    extension: str

    @classmethod
    def of(cls, path: str) -> Name | None:
        f = parse(path)
        if not f.is_bids or f.malformed or f.duplicates:
            return None
        return cls(f.dirname, tuple(f.entities.items()), f.suffix, f.extension)

    def get(self, key: str) -> str | None:
        return dict(self.entities).get(key)

    def set(self, key: str, value: str | None) -> Name:
        """Set an entity in place (or remove it, with ``None``); a new one goes last."""
        items = [(k, v) for k, v in self.entities if k != key or value is not None]
        if value is not None:
            if key in dict(items):
                items = [(k, value if k == key else v) for k, v in items]
            else:
                items.append((key, value))
        return replace(self, entities=tuple(items))

    def move(self, src: str, dst: str, value: str | None = None) -> Name:
        """Move the value of ``src`` (or ``value``) to ``dst``, which must be unset."""
        if self.get(dst) is not None:
            raise Conflict('M102', f'{dst}-{self.get(dst)} is already set.')
        new = self.get(src) if value is None else value
        return self.set(src, None).set(dst, new)

    def _join(self, base: str) -> str:
        return f'{self.dirname}/{base}' if self.dirname else base

    def raw(self) -> str:
        """The path with the entities in their current order."""
        parts = [f'{k}-{v}' for k, v in self.entities] + ([self.suffix] if self.suffix else [])
        return self._join('_'.join(parts) + self.extension)

    def path(self) -> str:
        """The path with the entities in the order of the rule set (R99)."""
        f = FileName(
            path='', entities=dict(self.entities), suffix=self.suffix, extension=self.extension
        )
        return self._join(serialize(f, list(load_ruleset().order)))


@dataclass
class Context:
    snapshot: Snapshot
    config: Config
    headers: HeaderIndex
    res: ResPlan
    path: str = ''


Rule = Callable[[Name, Context], Name]
#: The rules, in the order they apply: (code, summary, function)
RULES: list[tuple[str, str, Rule]] = []


def rule(code: str, summary: str):
    def decorator(func: Rule) -> Rule:
        RULES.append((code, summary, func))
        return func

    return decorator


def _desc(pattern: str, n: Name) -> re.Match | None:
    return re.fullmatch(pattern, n.get('desc') or '')


@rule('R01', 'Atlas labels that are versions or typos become names (config atlas_labels).')
def r01(n: Name, ctx: Context) -> Name:
    new = ctx.config.atlas_label(ctx.snapshot.name, n.get('atlas') or '')
    return n.set('atlas', new) if new else n


@rule('R02', 'desc-DKT31 is an atlas: atlas-DKT31.')
def r02(n: Name, ctx: Context) -> Name:
    return n.move('desc', 'atlas') if n.get('desc') == 'DKT31' else n


@rule('R03', 'Schaefer desc-<N>Parcels<M>Networks becomes seg-<M>n_scale-<N>.')
def r03(n: Name, ctx: Context) -> Name:
    m = _desc(r'([0-9]+)Parcels([0-9]+)Networks', n)
    if not m:
        return n
    n = n.move('desc', 'seg', f'{m[2]}n')
    if n.get('scale') is not None:
        raise Conflict('M102', f'scale-{n.get("scale")} is already set.')
    return n.set('scale', m[1])


@rule('R04', 'DiFuMo desc-<N>dimensions becomes scale-<N>.')
def r04(n: Name, ctx: Context) -> Name:
    m = _desc(r'([0-9]+)dimensions', n)
    return n.move('desc', 'scale', m[1]) if m else n


@rule('R05', 'desc-level<N> (atlas hierarchies) becomes scale-<N>.')
def r05(n: Name, ctx: Context) -> Name:
    m = _desc(r'level([0-9]+)', n)
    return n.move('desc', 'scale', m[1]) if m else n


@rule('R06', 'Harvard-Oxford thresholds desc-th<N> become seg-th<N>.')
def r06(n: Name, ctx: Context) -> Name:
    return n.move('desc', 'seg') if _desc(r'th[0-9]+', n) else n


@rule('R07', 'Tissue classes desc-CSF, desc-GM and desc-WM become label- (masks keep desc).')
def r07(n: Name, ctx: Context) -> Name:
    if n.get('desc') in TISSUES and n.suffix != 'mask':
        return n.move('desc', 'label')
    return n


@rule('R08', 'label-SCGM becomes label-SGM.')
def r08(n: Name, ctx: Context) -> Name:
    return n.set('label', 'SGM') if n.get('label') == 'SCGM' else n


@rule('R09', 'Masks say what they cover with desc: label-<x>_mask becomes desc-<x>_mask.')
def r09(n: Name, ctx: Context) -> Name:
    if n.suffix == 'mask' and n.get('label') is not None:
        return n.move('label', 'desc')
    return n


def _described(ctx: Context) -> list[Name]:
    """The data files the sidecar at ``ctx.path`` applies to (BIDS inheritance, old names)."""
    sidecar = Name.of(ctx.path)
    if sidecar is None:
        return []
    found = []
    for path in ctx.snapshot.entries:
        f = Name.of(path)
        if (
            f is not None
            and f.extension != '.json'
            and f.suffix == sidecar.suffix
            and (
                not sidecar.dirname
                or f.dirname == sidecar.dirname
                or f.dirname.startswith(sidecar.dirname + '/')
            )
            and set(sidecar.entities) <= set(f.entities)
        ):
            found.append(f)
    return found


@rule('R10', 'A map of a statistic (stat-<x>) is a statmap, not a dseg.')
def r10(n: Name, ctx: Context) -> Name:
    if n.get('stat') is None or n.suffix != 'dseg':
        return n
    # Only files a statmap can be: volumes, and the sidecars of volumes. A table or a label
    # GIFTI with stat-<x> keeps its suffix, and so does a sidecar that applies only to them
    volumes = set(load_ruleset().suffixes['statmap']['extensions']) - {'.json'}
    if n.extension != '.json':
        return replace(n, suffix='statmap') if n.extension in volumes else n
    kinds = {f.extension in volumes for f in _described(ctx)}
    if kinds == {True, False}:
        raise Conflict(
            'M114',
            'The sidecar applies to volumes, which become statmap, and to files that keep dseg.',
        )
    return n if kinds == {False} else replace(n, suffix='statmap')


@rule('R12', 'Each volume takes the res key of its grid (R11, R12, R16, R19: see res.py).')
def r12(n: Name, ctx: Context) -> Name:
    key = ctx.res.keys.get(ctx.path)
    return n.set('res', key) if key is not None else n


@rule('R13', 'Boundary meshes of atlas labels (.label.gii, no suffix) become _boundary.surf.gii.')
def r13(n: Name, ctx: Context) -> Name:
    if n.suffix is not None or n.extension != '.label.gii' or n.get('label') is None:
        return n
    if n.get('desc') is not None and not _desc(r'k[0-9]+', n):
        return n
    header, _ = ctx.headers.get(f'{ctx.snapshot.name}/{ctx.path}', None)
    if header is None or header.intent != 'NIFTI_INTENT_POINTSET' or header.arrays != 2:
        what = 'no header facts' if header is None else f'{header.intent}, {header.arrays} arrays'
        raise Conflict('M112', f'Not a mesh (pointset and triangles): {what}.')
    return replace(n.set('desc', None), suffix='boundary', extension='.surf.gii')


@rule('R14', 'The suffix PET becomes pet.')
def r14(n: Name, ctx: Context) -> Name:
    return replace(n, suffix='pet') if n.suffix == 'PET' else n


@rule('R16', 'Index values are not zero-padded (cohort, scale, inv; res is R12).')
def r16(n: Name, ctx: Context) -> Name:
    for key in INDEXES:
        value = n.get(key)
        if value and value.isdigit() and value != (value.lstrip('0') or '0'):
            n = n.set(key, value.lstrip('0') or '0')
    return n


@rule('R17', 'dparc.label.gii files are cortex masks: mask.label.gii.')
def r17(n: Name, ctx: Context) -> Name:
    return replace(n, suffix='mask') if n.suffix == 'dparc' else n


@rule('R18', 'Surface data are .shape.gii: myelinmap.func.gii becomes myelinmap.shape.gii.')
def r18(n: Name, ctx: Context) -> Name:
    if n.suffix == 'myelinmap' and n.extension == '.func.gii':
        return replace(n, extension='.shape.gii')
    return n


@rule('R20', 'Lookup tables do not depend on a grid: they lose res.')
def r20(n: Name, ctx: Context) -> Name:
    if n.extension == '.tsv' and n.suffix in ('dseg', 'probseg'):
        return n.set('res', None)
    return n


@rule('R21', 'A probseg of one volume names its class with label: desc-<x> becomes label-<x>.')
def r21(n: Name, ctx: Context) -> Name:
    if n.suffix != 'probseg' or n.extension not in VOLUME_EXTENSIONS:
        return n
    if n.get('desc') is None or n.get('label') is not None:
        return n
    entry = ctx.snapshot.entries[ctx.path]
    header, state = ctx.headers.get(f'{ctx.snapshot.name}/{ctx.path}', entry.md5)
    if header is None:
        raise Conflict('M111' if state == 'stale' else 'M110', f'Header facts {state}.')
    return n.move('desc', 'label') if header.volumes == 1 else n


#: Rules outside ``RULES``: R15 renames a file that has no BIDS name, and R99 comes last
OTHER_RULES = {
    'R15': 'template_sample.tsv becomes tpl-<label>_participants.tsv.',
    'R22': 'A file renamed onto a file with the same bytes merges into it (its row stays).',
    'R99': 'Entities are written in the order of the rule set.',
}


def _participants(path: str, label: str) -> str | None:
    """R15: ``template_sample.tsv`` becomes ``tpl-<label>_participants.tsv``."""
    head, _, base = path.rpartition('/')
    if base != 'template_sample.tsv':
        return None
    new = f'tpl-{label}_participants.tsv'
    return f'{head}/{new}' if head else new


@dataclass
class NamePlan:
    """The new names of a template's files."""

    template: str
    renames: dict[str, str] = field(default_factory=dict)
    """Old path -> new path (only files whose name changes)."""
    removed: dict[str, str] = field(default_factory=dict)
    """Old path -> the decision that removes it (rows ``n/a``)."""
    merged: set[str] = field(default_factory=set)
    """Renamed files that land on a file with the same bytes: they go, their row stays."""
    rules: dict[str, tuple[str, ...]] = field(default_factory=dict)
    """Old path -> the rules and decisions that changed its name."""
    res: ResPlan = field(default_factory=ResPlan)
    findings: list[Finding] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return any(f.blocking for f in self.findings)

    def new_paths(self, paths) -> dict[str, str]:
        """Every path of the result, from the old one (removed and merged files left out)."""
        return {
            old: self.renames.get(old, old)
            for old in paths
            if old not in self.removed and old not in self.merged
        }


def _apply(decision, n: Name) -> Name:
    """The name ``n`` with the entities, suffix and extension a decision sets."""
    for key, value in decision.set.items():
        if key == 'suffix':
            n = replace(n, suffix=value)
        elif key == 'extension':
            n = replace(n, extension=value)
        else:
            n = n.set(key, value)
    return n


def _removed(path: str, decisions) -> bool:
    """Whether a decision of the config removes the file (as ``_rename`` applies them)."""
    if any(decision.path == path for decision in decisions):
        return True
    n = Name.of(path)
    if n is None:
        return False
    for decision in decisions:
        if decision.matches(dict(n.entities), n.suffix, n.extension):
            if decision.remove:
                return True
            n = _apply(decision, n)
    return False


def _rename(path: str, ctx: Context, used: Counter) -> tuple[str | None, list[str]]:
    """The new path of one file (``None``: removed) and what renamed it."""
    label = ctx.snapshot.label
    for decision in ctx.config.renames_for(ctx.snapshot.name):
        if decision.path == path:  # a path decision removes its file (the config checks it)
            used[decision.id] += 1
            return None, [decision.id]
    n = Name.of(path)
    if n is None:
        new = _participants(path, label)
        return (new, ['R15']) if new else (path, [])
    fired = []
    for decision in ctx.config.renames_for(ctx.snapshot.name):
        if not decision.matches(dict(n.entities), n.suffix, n.extension):
            continue
        used[decision.id] += 1
        fired.append(decision.id)
        if decision.remove:
            return None, fired
        n = _apply(decision, n)
    for code, _, func in RULES:
        new = func(n, ctx)
        if new != n:
            fired.append(ctx.res.rules.get(path, code) if code == 'R12' else code)
            n = new
    if n.path() != n.raw():
        fired.append('R99')
    return n.path(), fired


def plan_names(snapshot: Snapshot, config: Config, headers: HeaderIndex) -> NamePlan:
    """Plan the new name of every file of ``snapshot``."""
    decisions = config.renames_for(snapshot.name)
    gone = {path for path in snapshot.entries if _removed(path, decisions)}
    res = plan_res(snapshot, headers, config.assigned(snapshot.name), skip=gone)
    plan = NamePlan(template=snapshot.name, res=res, findings=list(res.findings))
    ctx = Context(snapshot=snapshot, config=config, headers=headers, res=res)
    used: Counter = Counter()
    for path in sorted(snapshot.entries, key=str.encode):
        ctx.path = path
        try:
            new, fired = _rename(path, ctx, used)
        except Conflict as exc:
            plan.findings.append(Finding(exc.code, path, str(exc)))
            continue
        if new is None:
            plan.removed[path] = fired[-1]
            plan.rules[path] = tuple(fired)
        elif new != path:
            plan.renames[path] = new
            plan.rules[path] = tuple(fired)
    # Files that would share a name and have the same bytes (a copy kept for an older name)
    # merge: the one that needed fewest rules keeps the name, and the others go, their old
    # names becoming rows of the renames table (R22)
    groups = defaultdict(list)
    for old, new in plan.new_paths(snapshot.entries).items():
        groups[new].append(old)
    for new, olds in sorted(groups.items()):
        content = {(snapshot.entries[o].md5, snapshot.entries[o].size) for o in olds}
        if len(olds) < 2 or len(content) > 1 or None in next(iter(content)):
            continue
        keep = min(olds, key=lambda o: (o != new, len(plan.rules.get(o, ())), o.encode()))
        for old in sorted(set(olds) - {keep}):
            plan.merged.add(old)
            plan.rules[old] += ('R22',)
    for decision in config.renames_for(snapshot.name):
        if used[decision.id] != decision.count:
            plan.findings.append(
                Finding(
                    'M108',
                    f'renames/{decision.id}',
                    f'Matches {used[decision.id]} files, not {decision.count}.',
                )
            )
        # A decision must not match the names it gives, or planning again would reapply it
        again = sorted(
            new
            for new in plan.new_paths(snapshot.entries).values()
            if (f := parse(new)).is_bids and decision.matches(f.entities, f.suffix, f.extension)
        )
        if again:
            message = f'Also matches {len(again)} new names, such as {again[0]}.'
            plan.findings.append(Finding('M113', f'renames/{decision.id}', message))
    plan.findings += _guards(snapshot, plan)
    plan.findings += _uncovered(snapshot, plan)
    plan.findings.sort()
    return plan


def _guards(snapshot: Snapshot, plan: NamePlan) -> list[Finding]:
    found = []
    result = plan.new_paths(snapshot.entries)
    by_new = defaultdict(list)
    by_case = defaultdict(set)
    for old, new in result.items():
        by_new[new].append(old)
        by_case[new.lower()].add(new)
    olds = {old for old, _ in snapshot.rows}
    for old, new in sorted(plan.renames.items()):
        if len(by_new[new]) > 1:
            others = ', '.join(o for o in by_new[new] if o != old)
            found.append(Finding('M103', old, f'{new} is also the new name of {others}.'))
        if len(by_case[new.lower()]) > 1:
            others = ', '.join(sorted(by_case[new.lower()] - {new}))
            found.append(Finding('M104', old, f'{new} differs from {others} in case only.'))
        if new in olds:
            found.append(Finding('M105', old, f'{new} is an old name in .renames.tsv.'))
        if any(r.match(new) for r in V2_ONLY) and not any(r.match(old) for r in V2_ONLY):
            found.append(Finding('M106', old, f'{new} is left out of the legacy skeleton.'))
        if new.rpartition('/')[0] != old.rpartition('/')[0]:
            found.append(Finding('M107', old, f'{new} is in another directory.'))
    return found


def _uncovered(snapshot: Snapshot, plan: NamePlan) -> list[Finding]:
    """M101: errors of the naming checks (strict) on the new names."""
    result = plan.new_paths(snapshot.entries)
    back = {new: old for old, new in result.items()}
    tree = MappingTree(
        snapshot.name, {new: snapshot.entries[old].content for old, new in result.items()}
    )
    errors = []
    for issue in validate_template(tree, mode='strict', level='names'):
        if issue.severity != 'error' or not issue.path:
            continue
        old = back.get(issue.path, issue.path)
        where = '' if old == issue.path else f' (as {issue.path})'
        errors.append((old, f'{issue.code} {issue.message}{where}'))
    # One proposal per pattern of old names: the entities that are not sampling entities
    patterns = {}
    for old, _ in errors:
        f = parse(old)
        if f.is_bids and not f.malformed:
            match = {k: v for k, v in f.entities.items() if k not in SAMPLING}
            patterns[old] = {**match, 'suffix': f.suffix, 'extension': f.extension}
    proposals = {}
    for n, match in enumerate(sorted({tuple(m.items()) for m in patterns.values()}), start=1):
        decision = Rename('', snapshot.name, dict(match), 1, '')
        count = sum(
            decision.matches(f.entities, f.suffix, f.extension)
            for f in map(parse, snapshot.entries)
            if f.is_bids
        )
        proposals[match] = proposal(snapshot.name, dict(match), count, n)
    return [
        Finding('M101', old, message, proposals.get(tuple(patterns.get(old, {}).items()), ''))
        for old, message in errors
    ]


def rows_of(plan: NamePlan) -> dict[str, str]:
    """The rows this plan adds to ``.renames.tsv`` (renamed files, and ``n/a``)."""
    return {**plan.renames, **dict.fromkeys(plan.removed, NA)}


def archive_table(plans: Mapping[str, NamePlan]) -> str:
    """Every rename of the Archive: ``old_path``, ``new_path`` (or ``n/a``) and ``rules``."""
    lines = []
    for name, plan in plans.items():
        for old, new in rows_of(plan).items():
            path = new if new == NA else f'{name}/{new}'
            lines.append(f'{name}/{old}\t{path}\t{" ".join(plan.rules[old])}')
    lines.sort(key=str.encode)
    return 'old_path\tnew_path\trules\n' + ''.join(f'{line}\n' for line in lines)
