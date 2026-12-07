"""The migration plan of a template: its new names, its new content, and its renames rows.

:func:`plan_template` is pure: the same snapshot, config, header facts, files written by
hand and date give the same plan. Rows follow the policy ``content_change: freeze``: a
renamed file keeps a rename row when its bytes stay, and takes an ``n/a`` row when they
change (its old name keeps serving its last old bytes).

A plan is applied in two commits: the names (renames, merges and removals, with their
rows), then the content. :meth:`Plan.names_entries` is the template between the two.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from ..validate import validate_template
from ..validate.core import Issue
from .config import Config
from .content import DESCRIPTION, ContentPlan, plan_content
from .findings import Finding
from .headers import HeaderIndex
from .labels import LabelIndex
from .legacy import check_gate, previous_names
from .names import NamePlan, plan_names, rows_of
from .renames import merge_fragment
from .scripts import Mention, scan_scripts
from .snapshot import NA, Entry, Snapshot


@dataclass
class Plan:
    """What the migration of one template does."""

    template: str
    names: NamePlan
    content: ContentPlan
    rows: dict[str, str] = field(default_factory=dict)
    """Rows this plan adds to ``.renames.tsv``: old path -> new path, or ``n/a``."""
    fragment: list[tuple[str, str]] = field(default_factory=list)
    """Every row of ``.renames.tsv`` after the migration."""
    before: list[Issue] = field(default_factory=list)
    """The template before the migration, validated in strict mode (metadata level)."""
    base: str = ''
    """Fingerprint of the snapshot the plan was made from."""
    result: str = ''
    """Fingerprint of the template after the migration."""
    names_rows: list[tuple[str, str]] = field(default_factory=list)
    """Every row of ``.renames.tsv`` after the first commit (the names)."""
    names_result: str = ''
    """Fingerprint of the template after the first commit."""
    gate: list[Finding] = field(default_factory=list)
    """Names of the legacy skeleton the result would drop (M301)."""
    scripts: dict[str, list[Mention] | None] = field(default_factory=dict)
    """The files of ``scripts/``, kept as they are, with the changed names they contain."""

    @property
    def findings(self) -> list[Finding]:
        return sorted(self.names.findings + self.content.findings + self.gate)

    @property
    def blocked(self) -> bool:
        return any(f.blocking for f in self.findings)

    def names_entries(self, snapshot: Snapshot) -> dict[str, Entry]:
        """The visible files after the first commit: the same files under their new names."""
        return {
            new: snapshot.entries[old]
            for old, new in self.names.new_paths(snapshot.entries).items()
        }

    def entries(self, snapshot: Snapshot) -> dict[str, Entry]:
        """The visible files after the migration, as a snapshot holds them."""
        old_of = {new: old for old, new in self.names.new_paths(snapshot.entries).items()}
        out = {}
        for path, data in self.content.files.items():
            if path in old_of and path not in self.content.writes:
                out[path] = snapshot.entries[old_of[path]]
            else:
                out[path] = Entry(size=len(data), md5=hashlib.md5(data).hexdigest(), content=data)
        return out


def rows(snapshot: Snapshot, names: NamePlan, content: ContentPlan) -> dict[str, str]:
    """The rows a migration adds (``content_change: freeze``)."""
    out = rows_of(names)
    for old, new in names.renames.items():
        entry = snapshot.entries[old]
        if old not in names.merged and entry.content is not None and new in content.writes:
            out[old] = NA
    old_of = {new: old for old, new in names.new_paths(snapshot.entries).items()}
    for path in content.deleted:
        out[old_of.get(path, path)] = NA
    return out


def plan_template(
    snapshot: Snapshot,
    config: Config,
    headers: HeaderIndex,
    *,
    date: str,
    authored: Mapping[str, bytes] | None = None,
    labels: LabelIndex | None = None,
    legacy: Collection[str] | None = None,
) -> Plan:
    """Plan the migration of one template to TemplateFlow 2.0.

    ``labels`` are the facts about segmentations (by default, those shipped with tfmanager);
    ``legacy`` the template's names in the legacy skeleton (by default, its current names).
    """
    names = plan_names(snapshot, config, headers)
    content = plan_content(
        snapshot, names, config, date=date, authored=authored, headers=headers, labels=labels
    )
    plan = Plan(template=snapshot.name, names=names, content=content)
    plan.rows = rows(snapshot, names, content)
    plan.fragment = merge_fragment(snapshot.rows, plan.rows)
    plan.names_rows = merge_fragment(snapshot.rows, rows_of(names))
    plan.before = validate_template(snapshot.tree(), 'strict', 'metadata')
    plan.base = snapshot.fingerprint()
    middle = Snapshot(snapshot.name, plan.names_entries(snapshot), tuple(plan.names_rows))
    plan.names_result = middle.fingerprint()
    result = Snapshot(snapshot.name, plan.entries(snapshot), tuple(plan.fragment))
    plan.result = result.fingerprint()
    previous = previous_names(snapshot) if legacy is None else set(legacy)
    plan.gate = check_gate(content.files, plan.fragment, previous)
    plan.scripts = scan_scripts(snapshot, names, content.deleted)
    return plan


RES_COLUMNS = ('template', 'res', 'cohort', 'zooms', 'shape', 'origin', 'status')


def res_table(plans: Mapping[str, Plan]) -> str:
    """The ``res`` blocks of the migrated Archive, one row per block or cohort override.

    ``status`` says where a block comes from: ``kept`` (described, and its files on it),
    ``rebuilt`` (from its files, which none of them matched) or ``new``.
    """
    lines = ['\t'.join(RES_COLUMNS)]

    def cell(value) -> str:
        return NA if value is None else json.dumps(value, separators=(', ', ': '))

    for name in sorted(plans):
        plan = plans[name]
        data = plan.content.files.get(DESCRIPTION)
        desc = json.loads(data) if data else {}
        blocks = desc.get('res') if isinstance(desc.get('res'), dict) else {}
        cohorts = desc.get('cohort') if isinstance(desc.get('cohort'), dict) else {}
        for key in sorted(blocks, key=int):
            block = plan.names.res.blocks.get(key)
            status = block.status if block else 'kept'
            places = [(NA, blocks[key])] + [
                (c, ((cohorts[c] or {}).get('res') or {})[key])
                for c in sorted(cohorts, key=int)
                if key in ((cohorts[c] or {}).get('res') or {})
            ]
            for cohort, grid in places:
                values = [cell(grid.get(f)) for f in ('zooms', 'shape', 'origin')]
                lines.append('\t'.join([name, key, cohort, *values, status]))
    return '\n'.join(lines) + '\n'
