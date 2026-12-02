"""Issues, contexts and the registry of checks."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from functools import cached_property

from ..naming import FileName, parse
from ..ruleset import RuleSet, load_ruleset
from ..tree import Tree, visible

SEVERITIES = ('error', 'warning', 'info')
#: Validation levels, each including the previous ones
LEVELS = ('names', 'metadata', 'content')
MODES = ('auto', 'strict', 'legacy')


@dataclass(frozen=True)
class Issue:
    code: str
    slug: str
    severity: str
    message: str
    template: str | None = None
    path: str | None = None
    """Path relative to the template directory (or to the Archive for TF8xx)."""
    suggestion: str | None = None
    """A suggested value, e.g. the file's name in BIDS order."""
    autofix: str | None = None
    """``'safe'`` or ``'unsafe'`` when ``tfmgr sanitize --fix`` / ``--fix-unsafe`` corrects it."""

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}

    @property
    def location(self) -> str:
        parts = [p for p in (self.template, self.path) if p]
        return '/'.join(parts)


@dataclass
class Context:
    """What checks of one template see."""

    tree: Tree
    mode: str = 'auto'
    level: str = 'metadata'
    ruleset: RuleSet = field(default_factory=load_ruleset)
    issues: list[Issue] = field(default_factory=list)

    def __post_init__(self):
        if self.mode not in MODES:
            raise ValueError(f'Unknown mode {self.mode}')
        if self.level not in LEVELS:
            raise ValueError(f'Unknown level {self.level}')
        if self.mode == 'auto':
            self.mode = 'legacy' if is_legacy(self.description) else 'strict'

    @property
    def legacy(self) -> bool:
        return self.mode == 'legacy'

    @cached_property
    def files(self) -> list[str]:
        """Visible files (hidden paths such as ``.datalad/`` and ``.renames.tsv`` excluded)."""
        return visible(self.tree.files())

    @cached_property
    def parsed(self) -> dict[str, FileName]:
        return {path: parse(path) for path in self.files}

    @cached_property
    def bids_files(self) -> dict[str, FileName]:
        return {p: f for p, f in self.parsed.items() if f.is_bids}

    @cached_property
    def description(self) -> dict | None:
        """template_description.json, or ``None`` if missing or invalid."""
        data = self.tree.read_bytes('template_description.json')
        if data is None:
            return None
        try:
            value = json.loads(data)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def json(self, path: str):
        """Parsed JSON of a file (``None`` if missing or invalid; reported by TF300)."""
        data = self.tree.read_bytes(path)
        if data is None:
            return None
        try:
            return json.loads(data)
        except ValueError:
            return None

    def report(
        self,
        code: str,
        path: str | None,
        message: str,
        suggestion: str | None = None,
        autofix: str | None = None,
    ):
        rule = self.ruleset.rule(code)
        severity = rule.legacy if self.legacy else rule.severity
        self.issues.append(
            Issue(
                code=code,
                slug=rule.slug,
                severity=severity,
                message=message,
                template=self.tree.name,
                path=path,
                suggestion=suggestion,
                autofix=autofix,
            )
        )

    def at_level(self, level: str) -> bool:
        return LEVELS.index(self.level) >= LEVELS.index(level)


def version_tuple(value) -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in str(value).split('.')[:3])
    except ValueError:
        return (0,)


def is_legacy(description: dict | None) -> bool:
    """Whether a template predates TemplateFlow 2.0 (its TemplateFlowVersion is older)."""
    if not description:
        return True
    return version_tuple(description.get('TemplateFlowVersion', '0')) < (2, 0, 0)


Check = Callable[[Context], None]
CHECKS: list[tuple[str, Check]] = []


def check(level: str = 'names'):
    """Register a template check run at ``level`` and above."""

    def decorator(func: Check) -> Check:
        CHECKS.append((level, func))
        return func

    return decorator


def run_checks(ctx: Context) -> list[Issue]:
    # Import the modules that register checks
    from . import atlases, content, layout, licenses, metadata, names, tables  # noqa: F401

    for level, func in CHECKS:
        if ctx.at_level(level):
            func(ctx)
    return ctx.issues


def sort_issues(issues: list[Issue]) -> Iterator[Issue]:
    order = {s: i for i, s in enumerate(SEVERITIES)}
    yield from sorted(
        issues,
        key=lambda i: (i.template or '', order.get(i.severity, 9), i.code, i.path or ''),
    )
