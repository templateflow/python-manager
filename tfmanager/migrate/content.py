"""The content of a template's files in TemplateFlow 2.0: transforms T01 to T11.

The transforms read the files after the renames (annexed files have no content) and write
text files only, in this order:

* T05: references to files follow the renames (``bids::`` URIs and file names in JSON
  strings, ``Resolution`` keys), and paths into a TemplateFlow cache become ``bids::`` URIs;
  then the config's ``edits`` set or remove fields of JSON files (and create sidecars);
* T01 to T03: lookup tables and participants (:mod:`~tfmanager.migrate.lookups`), then
  the check of every lookup table against the label values of its images;
* T06: template_description.json takes the ``res`` blocks of the res plan, ``RRID:``
  prefixes, ``Funding`` as a list, cohort ages as ``[min, max]`` with their units, DOIs
  as URLs, and Authors and Curators written "Family, I." as "Family I";
* T04: the atlases table, from the config's cited rows
  (:mod:`~tfmanager.migrate.atlases`), with the page of each atlas that has one (also when
  written by hand, T10); the sidecars of atlas files lose the fields of the atlas as a whole;
* T07: licenses, from the config's cited table (:mod:`~tfmanager.migrate.licensing`): the
  License of the template, LICENSE with its SPDX header, the License of sidecars,
  ``docs/licenses`` texts;
* T10: files written by hand (README.md, ``docs/``);
* T08: the generated files (atlas descriptions, cohorts table);
* T09: ``.gitattributes`` (the config's text);
* the flip: ``BIDSVersion`` and ``TemplateFlowVersion`` change (T06) only when the result
  passes the validator in strict mode, at the metadata level (otherwise M205);
* T11: with the flip, a 2.0.0 entry at the top of CHANGES.

JSON files are written again only when their data change.
"""

from __future__ import annotations

import json
import re
import textwrap
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from ..add import normalize_reference
from ..generate import GenerateError, template_outputs
from ..ruleset import RuleSet, load_ruleset
from ..tables import dump_json
from ..tree import MappingTree
from ..validate import validate_template
from ..validate.atlases import PERSON
from ..validate.core import Issue
from ..validate.metadata import LOCAL_PATH
from .atlases import changes_item as atlases_item
from .atlases import plan_atlases, table_path
from .config import Config
from .findings import Finding
from .headers import HeaderIndex
from .labels import LabelIndex
from .licensing import LICENSES_DIR, changes_item, plan_licenses
from .lookups import check_labels, plan_tables
from .names import NamePlan
from .res import ResPlan
from .snapshot import Snapshot

#: Every transform, by code
TRANSFORMS = {
    'T01': 'Lookup tables in BIDS columns and format; extra columns described in sidecars.',
    'T02': 'Lookup tables written from their upstream source.',
    'T03': 'The participants table: participant_id, source_id, and a JSON sidecar.',
    'T04': 'The atlases table (cited rows, atlas pages); atlas-level fields leave the sidecars.',
    'T05': 'References to files follow the renames, in JSON files.',
    'T06': 'template_description.json in the form of TemplateFlow 2.0.',
    'T07': 'Licenses: SPDX License, LICENSE header and text, sidecars, docs/licenses texts.',
    'T08': 'Generated files: atlas descriptions and the cohorts table.',
    'T09': '.gitattributes: binary files and GIFTI in the annex, text files in git.',
    'T10': 'Files written by hand (README.md, docs/).',
    'T11': 'A 2.0.0 entry at the top of CHANGES.',
}
DESCRIPTION = 'template_description.json'
GITATTRIBUTES = '.gitattributes'
#: A path into a TemplateFlow cache (``.../templateflow/tpl-X/<path>``)
CACHE = re.compile(r'^\S*/templateflow/(?P<template>tpl-[A-Za-z0-9]+)/(?P<path>\S+)$')
DATE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
UNITS = {'yr': 'years', 'year': 'years', 'mo': 'months', 'month': 'months', 'wk': 'weeks'}
GRID_FIELDS = ('zooms', 'shape', 'origin')
#: A person written "Family, I.I." or "Family I.": TF310 wants "Family II"
LOOSE_PERSON = re.compile(r'^(?P<family>[^,]+?),?\s*(?P<initials>(?:[A-Z]\.?[\s-]*)+)$')
#: Generated atlas descriptions (T08)
ATLAS_DESCRIPTION = re.compile(r'^atlas-[0-9a-zA-Z+]+_description\.json$')
#: What CHANGES says about a change of template_description.json
PHRASES = {
    'res': 'res blocks follow the file names and the image headers',
    'RRID': 'RRID with its prefix',
    'Funding': 'Funding as a list',
    'ReferencesAndLinks': 'DOIs as URLs',
    'age': 'cohort ages as [min, max]',
    'units': 'cohort age units in full',
    'sex': 'cohort sex (was gender)',
    'Authors': 'Authors as "Family I"',
    'Curators': 'Curators as "Family I"',
}
VERSIONS = ('BIDSVersion', 'TemplateFlowVersion')


@dataclass
class ContentPlan:
    """The files of a template after the migration, and what changed them."""

    files: dict[str, bytes | None] = field(default_factory=dict)
    """Every visible file of the result: path -> content (``None``: annexed)."""
    writes: dict[str, bytes] = field(default_factory=dict)
    """Visible files the migration creates or changes."""
    deleted: set[str] = field(default_factory=set)
    """Files of the renamed tree that the migration deletes (stale generated files)."""
    hidden: dict[str, bytes] = field(default_factory=dict)
    """Hidden files to write (``.gitattributes``): a snapshot does not have them."""
    transforms: dict[str, tuple[str, ...]] = field(default_factory=dict)
    """Path -> the transforms and edits that wrote it."""
    flip: bool = False
    """Whether BIDSVersion and TemplateFlowVersion change (the result is strict-clean)."""
    after: list[Issue] = field(default_factory=list)
    """The result, validated in strict mode at the metadata level."""
    findings: list[Finding] = field(default_factory=list)


class _Files:
    """The files being transformed, and what wrote each."""

    def __init__(self, files: dict[str, bytes | None]):
        self.base = dict(files)
        self.files = dict(files)
        self.done: dict[str, list[str]] = defaultdict(list)
        self.deleted: set[str] = set()

    def write(self, path: str, data: bytes, code: str) -> None:
        if self.files.get(path) != data:
            self.files[path] = data
            self.done[path].append(code)
            self.deleted.discard(path)

    def delete(self, path: str) -> None:
        if path in self.files:
            del self.files[path]
            self.done.pop(path, None)
            if path in self.base:
                self.deleted.add(path)

    def json(self, path: str):
        data = self.files.get(path)
        if data is None:
            return None
        try:
            return json.loads(data)
        except ValueError:
            return None  # reported by TF300


def _has_data(files: Mapping[str, bytes | None], sidecar: str) -> bool:
    """Whether a file of ``files`` has ``sidecar`` (``<stem>.json``) as its own sidecar."""
    stem = sidecar.removesuffix('.json')
    return any(p != sidecar and p.startswith(f'{stem}.') for p in files)


def _walk(value, text, mapping):
    """``value`` with ``text`` applied to every string and ``mapping`` to every object."""
    if isinstance(value, str):
        return text(value)
    if isinstance(value, list):
        return [_walk(v, text, mapping) for v in value]
    if isinstance(value, dict):
        return mapping({k: _walk(v, text, mapping) for k, v in value.items()})
    return value


def references(snapshot: Snapshot, names: NamePlan):
    """T05 for the JSON data of one file: a function of the data, returning new data.

    >>> from tfmanager.migrate.snapshot import Entry
    >>> old, new = 'tpl-X_res-01_T1w.nii.gz', 'tpl-X_res-1_T1w.nii.gz'
    >>> snap = Snapshot('tpl-X', {old: Entry(1, 'm')})
    >>> plan = NamePlan('tpl-X', renames={old: new})
    >>> plan.res.keymap['01'] = '1'
    >>> follow = references(snap, plan)
    >>> follow({'Sources': [f'bids::tpl-X/{old}']})
    {'Sources': ['bids::tpl-X/tpl-X_res-1_T1w.nii.gz']}
    >>> follow({'Resolution': {'01': f'On the grid of {old}'}})
    {'Resolution': {'1': 'On the grid of tpl-X_res-1_T1w.nii.gz'}}
    >>> follow({'Reference': f'/Users/a/.cache/templateflow/tpl-X/{old}'})
    {'Reference': 'bids::tpl-X/tpl-X_res-1_T1w.nii.gz'}
    """
    renames = names.renames
    result = names.new_paths(snapshot.entries)
    current = set(result.values())
    moved = {old.rpartition('/')[2]: new.rpartition('/')[2] for old, new in renames.items()}
    moved = {old: new for old, new in moved.items() if old != new}
    pattern = None
    if moved:
        alternatives = '|'.join(map(re.escape, sorted(moved, key=lambda n: (-len(n), n))))
        pattern = re.compile(rf'(?<![\w.-])(?:{alternatives})(?![\w.-])')

    def text(value: str) -> str:
        match = CACHE.match(value) if LOCAL_PATH.search(value) else None
        if match and match['template'] == snapshot.name:
            path = result.get(match['path'], match['path'])
            if path in current:
                return f'bids::{snapshot.name}/{path}'
        return pattern.sub(lambda m: moved[m.group(0)], value) if pattern else value

    def mapping(value: dict) -> dict:
        keys = value.get('Resolution')
        if isinstance(keys, dict):
            value['Resolution'] = {names.res.keymap.get(k, k): v for k, v in keys.items()}
        return value

    return lambda data: _walk(data, text, mapping)


def res_blocks(desc: dict, res: ResPlan) -> tuple[dict, dict]:
    """T06: the ``res`` blocks of the template and the ``res`` overrides of its cohorts.

    A kept block keeps its values; a rebuilt or new one takes its files' grid. When only
    cohorts have files, the template's block takes the grid of the first cohort, and each
    other cohort the fields that differ (as ``effective_grid`` reads them).
    """
    declared = desc.get('res') if isinstance(desc.get('res'), dict) else {}
    cohorts = desc.get('cohort') if isinstance(desc.get('cohort'), dict) else {}
    old_of = {new: old for old, new in res.keymap.items() if old in declared}
    template: dict[str, dict] = {}
    per_cohort: dict[str, dict[str, dict]] = defaultdict(dict)
    # Blocks of files with a res, and keys that files without one matched (R12)
    for key in sorted(set(res.blocks) | set(res.keys.values()), key=int):
        block = res.blocks.get(key)
        if (block is None or block.status == 'kept') and key in old_of:
            template[key] = declared[old_of[key]]
            for name, cohort in cohorts.items():
                override = ((cohort or {}).get('res') or {}).get(old_of[key])
                if override:
                    per_cohort[name][key] = override
            continue
        if block is None:
            continue  # a key without a block (reported by TF330)
        grids = block.grids
        first = None if None in grids else min(grids, key=lambda c: (int(c), c))
        base = grids[first].as_dict()
        template[key] = base
        for name, grid in sorted(grids.items(), key=lambda kv: str(kv[0])):
            if name is None:
                continue
            diff = {k: v for k, v in grid.as_dict().items() if v != base[k]}
            if diff:
                per_cohort[name][key] = diff
    return template, dict(per_cohort)


def _cohort(cohort: dict, res: dict | None) -> dict:
    out = {k: v for k, v in cohort.items() if k not in GRID_FIELDS and k != 'res'}
    age = out.get('age')
    if isinstance(age, int | float) and not isinstance(age, bool):
        out['age'] = [age, age]
    elif isinstance(age, list) and len(age) == 1:
        out['age'] = [age[0], age[0]]
    if isinstance(out.get('units'), str):
        out['units'] = UNITS.get(out['units'], out['units'])
    if 'gender' in out and 'sex' not in out:
        gender = out.pop('gender')
        out['sex'] = '/'.join(map(str, gender)) if isinstance(gender, list) else str(gender)
    if res:
        out['res'] = res
    return out


def person(name: str) -> str:
    """A person as "Family I" when written "Family, I." with punctuation (otherwise as is).

    >>> [person(n) for n in ('Taylor, P.A.', 'Wu T.-L.', 'Esteban O.', 'Ramnani,N')]
    ['Taylor PA', 'Wu TL', 'Esteban O', 'Ramnani N']
    >>> [person(n) for n in ('Chakravarty, MM', 'Feng Shi', 'John H. Gilmore', 'Van Essen DC')]
    ['Chakravarty MM', 'Feng Shi', 'John H. Gilmore', 'Van Essen DC']
    """
    if PERSON.match(name):
        return name
    match = LOOSE_PERSON.match(name.strip())
    if match:
        new = f'{match["family"].strip()} {re.sub(r"[^A-Z]", "", match["initials"])}'
        if PERSON.match(new):
            return new
    return name


def description(desc: dict, res: ResPlan) -> dict:
    """T06: template_description.json in the form of TemplateFlow 2.0 (versions aside).

    >>> desc = {'RRID': 'SCR_1', 'Funding': {'NIH': ['R1', 'R2'], 'NSF': 'S3'},
    ...         'cohort': {'1': {'age': 36.0, 'units': 'yr', 'gender': ['5M', '4F']}}}
    >>> out = description(desc, ResPlan())
    >>> out['RRID'], out['Funding']
    ('RRID:SCR_1', ['NIH R1', 'NIH R2', 'NSF S3'])
    >>> out['cohort']
    {'1': {'age': [36.0, 36.0], 'units': 'years', 'sex': '5M/4F'}}
    """
    out = {k: v for k, v in desc.items() if k not in GRID_FIELDS}
    template, per_cohort = res_blocks(desc, res)
    if template:
        out['res'] = template
    else:
        out.pop('res', None)
    if isinstance(out.get('cohort'), dict):
        out['cohort'] = {
            name: _cohort(cohort, per_cohort.get(name)) if isinstance(cohort, dict) else cohort
            for name, cohort in out['cohort'].items()
        }
    rrid = out.get('RRID')
    if isinstance(rrid, str) and not rrid.startswith('RRID:'):
        out['RRID'] = f'RRID:{rrid}'
    funding = out.get('Funding')
    if isinstance(funding, dict):
        out['Funding'] = [
            f'{funder} {grant}'
            for funder, grants in funding.items()
            for grant in (grants if isinstance(grants, list) else [grants])
        ]
    for key in ('Authors', 'Curators'):
        if isinstance(out.get(key), list):
            out[key] = [person(p) if isinstance(p, str) else p for p in out[key]]
    refs = out.get('ReferencesAndLinks')
    if isinstance(refs, list):
        out['ReferencesAndLinks'] = [
            normalize_reference(r) if isinstance(r, str) else r for r in refs
        ]
    return out


def with_versions(desc: dict, rs: RuleSet) -> dict:
    return {**desc, 'BIDSVersion': rs.bids_version, 'TemplateFlowVersion': rs.version}


def _count(n: int, what: str) -> str:
    return f'{n} {what}' if n == 1 else f'{n} {what}s'


def changed_fields(before: dict, after: dict) -> list[str]:
    """What changed in template_description.json, for CHANGES (keys of ``PHRASES``).

    Cohort fields count on their own; a grid that moves into ``res`` counts as ``res``.

    >>> changed_fields({'zooms': [1, 1, 1], 'cohort': {'1': {'age': 3, 'origin': [0, 0, 0]}}},
    ...                {'res': {}, 'cohort': {'1': {'age': [3, 3], 'res': {}}}})
    ['res', 'age']
    """
    out = []
    for key in {**before, **after}:
        if before.get(key) == after.get(key):
            continue
        if key in GRID_FIELDS:
            out.append('res')
        elif key == 'cohort':
            old = before.get(key) if isinstance(before.get(key), dict) else {}
            new = after.get(key) if isinstance(after.get(key), dict) else {}
            for name in {**old, **new}:
                a, b = old.get(name) or {}, new.get(name) or {}
                if not isinstance(a, dict) or not isinstance(b, dict):
                    out.append(key)
                    continue
                for field_ in {**a, **b}:
                    if a.get(field_) != b.get(field_):
                        what = 'res' if field_ in GRID_FIELDS else field_
                        out.append('sex' if what == 'gender' else what)
        else:
            out.append(key)
    return list(dict.fromkeys(out))


def changes_entry(
    version: str,
    date: str,
    rs: RuleSet,
    *,
    renamed: int,
    removed: int,
    fields: list[str],
    references: list[str],
    edited: dict[str, list[str]],
    created: list[str],
    rewritten: Sequence[str] = (),
    licenses: str | None = None,
    atlases: str | None = None,
) -> str:
    """T11: the entry of CHANGES (BIDS form: version and date, then indented items).

    >>> print(changes_entry('2.0.0', '2027-01-15', load_ruleset(), renamed=2, removed=0,
    ...       fields=['res', 'BIDSVersion'], references=[], edited={}, created=['README.md']))
    2.0.0 2027-01-15
      - File names follow TemplateFlow 2.0 (BIDS 1.11.0): 2 files renamed. .renames.tsv
        lists the former names, which the TemplateFlow client serves, with a warning,
        until its version 27.0.
      - template_description.json: res blocks follow the file names and the image
        headers; BIDSVersion 1.11.0, TemplateFlowVersion 2.0.0.
      - New files: README.md.
    <BLANKLINE>
    """
    items = []
    if renamed or removed:
        what = _count(renamed, 'file') + ' renamed'
        if removed:
            what += f' and {removed} removed'
        items.append(
            f'File names follow TemplateFlow 2.0 (BIDS {rs.bids_version}): {what}. .renames.tsv'
            ' lists the former names, which the TemplateFlow client serves, with a warning,'
            ' until its version 27.0.'
        )
    phrases = [PHRASES.get(f, f'{f} updated') for f in fields if f not in VERSIONS]
    if any(f in fields for f in VERSIONS):
        phrases.append(f'BIDSVersion {rs.bids_version}, TemplateFlowVersion {rs.version}')
    if phrases:
        items.append(f'{DESCRIPTION}: {"; ".join(phrases)}.')
    if licenses:
        items.append(licenses)
    if atlases:
        items.append(atlases)
    if references:
        files = _count(len(references), 'JSON file')
        items.append(f'References to renamed files follow the new names in {files}.')
    for path, keys in sorted(edited.items()):
        items.append(f'{path.rpartition("/")[2]}: {", ".join(keys)} corrected.')
    if rewritten:
        items.append(f'Rewritten: {", ".join(rewritten)}.')
    if created:
        items.append(f'New files: {", ".join(created)}.')
    lines = [f'{version} {date}']
    for item in items:
        lines += textwrap.wrap(
            item, 86, initial_indent='  - ', subsequent_indent='    ', break_on_hyphens=False
        )
    return '\n'.join(lines) + '\n'


def plan_content(
    snapshot: Snapshot,
    names: NamePlan,
    config: Config,
    *,
    date: str,
    authored: Mapping[str, bytes] | None = None,
    ruleset: RuleSet | None = None,
    headers: HeaderIndex | None = None,
    labels: LabelIndex | None = None,
) -> ContentPlan:
    """Plan the content of every file of ``snapshot`` after the renames of ``names``.

    ``date`` (``YYYY-MM-DD``) dates the entry of CHANGES; ``authored`` holds files written
    by hand (path relative to the template -> content). The facts about headers and labels
    are those shipped with tfmanager unless given.
    """
    if not DATE.match(date):
        raise ValueError(f'{date!r} is not a date (YYYY-MM-DD).')
    rs = ruleset or load_ruleset()
    plan = ContentPlan()
    result = names.new_paths(snapshot.entries)
    work = _Files({new: snapshot.entries[old].content for old, new in result.items()})

    # T05, then the config's edits
    follow = references(snapshot, names)
    for path in sorted(work.files, key=str.encode):
        data = work.json(path) if path.endswith('.json') else None
        if data is not None and (new := follow(data)) != data:
            work.write(path, dump_json(new).encode(), 'T05')
    edited: dict[str, list[str]] = {}
    for edit in config.edits_for(snapshot.name):
        create = edit.create and edit.path not in work.files
        data = {} if create else work.json(edit.path)
        if create and not _has_data(work.files, edit.path):
            message = f'{edit.path} would be the sidecar of no file (after the renames).'
            plan.findings.append(Finding('M108', f'edits/{edit.id}', message))
            continue
        if not isinstance(data, dict):
            what = 'is not a file of the template' if data is None else 'is not a JSON object'
            message = f'{edit.path} {what} (after the renames).'
            plan.findings.append(Finding('M108', f'edits/{edit.id}', message))
            continue
        new = edit.apply(data)
        if new != data or create:
            work.write(edit.path, dump_json(new).encode(), edit.id)
            if not create:
                keys = edited.setdefault(edit.path, [])
                keys += [k for k in (*edit.set, *edit.remove) if k not in keys]

    # T01 to T03, then the check of the lookup tables against their images
    old_of = {new: old for old, new in result.items()}
    md5s = {old: entry.md5 for old, entry in snapshot.entries.items()}
    labels = labels or LabelIndex.bundled()
    plan.findings += plan_tables(
        snapshot.name,
        work.files,
        work.write,
        work.delete,
        config,
        old_of=old_of,
        md5s=md5s,
        labels=labels,
    )
    plan.findings += check_labels(
        snapshot.name,
        work.files,
        old_of=old_of,
        md5s=md5s,
        labels=labels,
        headers=headers or HeaderIndex.bundled(),
    )

    # T06, but the versions
    desc = work.json(DESCRIPTION)
    before = dict(desc) if isinstance(desc, dict) else None
    if isinstance(desc, dict):
        work.write(DESCRIPTION, dump_json(description(desc, names.res)).encode(), 'T06')

    # T04, then T07 (which reads the license column of the atlases table)
    plan.findings += plan_atlases(
        snapshot.name, work.files, work.write, config, pages=authored or {}
    )
    plan.findings += plan_licenses(snapshot.name, work.files, work.write, config, rs)

    # T10, then T08
    for path, data in sorted((authored or {}).items()):
        if work.files.get(path, b'') is None:
            raise ValueError(f'{path}: written by hand over an annexed file.')
        work.write(path, data, 'T10')
    if 'README.md' not in work.files:
        plan.findings.append(Finding('M201', 'README.md', 'Missing (write it by hand).'))
    try:
        outputs = template_outputs(MappingTree(snapshot.name, work.files))
    except GenerateError as exc:
        plan.findings.append(Finding('M204', DESCRIPTION, str(exc)))
        outputs = {}
    for path, text in sorted(outputs.items()):
        if text is None:
            work.delete(path)
        else:
            work.write(path, text.encode(), 'T08')

    # T09
    if config.gitattributes:
        plan.hidden[GITATTRIBUTES] = config.gitattributes.encode()

    # The flip: versions change only when the result is strict-clean
    desc = work.json(DESCRIPTION)
    if isinstance(desc, dict):
        trial = {**work.files, DESCRIPTION: dump_json(with_versions(desc, rs)).encode()}
        issues = validate_template(MappingTree(snapshot.name, trial), 'strict', 'metadata')
        plan.flip = not any(i.severity == 'error' for i in issues)
        if plan.flip:
            work.write(DESCRIPTION, trial[DESCRIPTION], 'T06')
    plan.after = validate_template(MappingTree(snapshot.name, work.files), 'strict', 'metadata')
    if not plan.flip:
        errors = sum(i.severity == 'error' for i in plan.after)
        message = (
            f'Not strict-clean ({_count(errors, "error")}): BIDSVersion, TemplateFlowVersion'
            ' and CHANGES stay as they are.'
        )
        plan.findings.append(Finding('M205', DESCRIPTION, message))

    # T11, with the flip
    changes = work.files.get('CHANGES', b'') or b''
    text = changes.decode('utf-8', 'replace')
    if plan.flip and not text.lstrip().startswith(f'{rs.version} '):
        # The licenses have their own item (T07's sidecars and texts too)
        fields = [
            f for f in changed_fields(before or {}, work.json(DESCRIPTION) or {}) if f != 'License'
        ]
        licensing = changes_item(
            config, snapshot.name, work.base, work.files, work.done, (before or {}).get('License')
        )
        t07 = {
            p
            for p, codes in work.done.items()
            if codes == ['T07'] and (p.startswith(LICENSES_DIR) or p.endswith('.json'))
        }
        # The atlases too (the table and the descriptions it generates)
        atlases = atlases_item(snapshot.name, work.base, work.files, work.done)
        t04 = {
            p for p in work.files if p == table_path(snapshot.name) or ATLAS_DESCRIPTION.match(p)
        }
        removed = len(names.removed) + len(names.merged) + len(work.deleted)
        entry = changes_entry(
            rs.version,
            date,
            rs,
            renamed=len(names.renames) - len(names.merged),
            removed=removed,
            fields=fields,
            references=sorted(p for p, codes in work.done.items() if 'T05' in codes),
            edited=edited,
            created=sorted(
                p
                for p in work.files
                if p not in work.base and p != 'CHANGES' and p not in t07 | t04
            ),
            # Files written by hand over files of the template
            rewritten=sorted(
                p
                for p, codes in work.done.items()
                if 'T10' in codes and p in work.base and work.files.get(p) != work.base[p]
            ),
            licenses=licensing,
            atlases=atlases,
        )
        old = text.lstrip('\n')
        work.write('CHANGES', (entry + ('\n' + old if old else '')).encode(), 'T11')

    plan.files = work.files
    plan.deleted = work.deleted
    plan.writes = {p: d for p, d in work.files.items() if p in work.done and d != work.base.get(p)}
    plan.transforms = {
        p: tuple(dict.fromkeys(c)) for p, c in work.done.items() if p in plan.writes
    }
    plan.findings.sort()
    return plan
