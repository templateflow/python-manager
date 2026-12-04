"""Findings of a migration plan (M codes): what blocks a plan, and what needs a decision."""

from __future__ import annotations

from dataclasses import dataclass

#: Every finding, by code: (blocking, summary)
CODES = {
    'M101': (True, 'A new name breaks the naming rules (no rule or decision covers it).'),
    'M102': (True, 'A rule would set an entity the name already has.'),
    'M103': (True, 'Two files would take the same name.'),
    'M104': (True, 'Two names would differ only in letter case.'),
    'M105': (True, 'A new name is an old name of the renames table.'),
    'M106': (True, 'A file would move to a name the legacy skeleton leaves out.'),
    'M107': (True, 'A file would move to another directory.'),
    'M108': (True, 'A decision of the config matches no file, or not as many as it says.'),
    'M109': (True, 'The res key of a file is ambiguous.'),
    'M110': (True, 'The header facts of a volume are missing.'),
    'M111': (True, 'The header facts of a volume are stale (the file changed).'),
    'M112': (True, 'The content of a GIFTI file does not fit the rule that renames it.'),
    'M113': (True, 'A decision of the config also matches a new name (it would apply again).'),
    'M201': (False, 'README.md is missing: written by hand (T10), the template cannot flip.'),
    'M204': (True, 'A generated file cannot be computed (its metadata cannot be read).'),
    'M205': (False, 'The result is not strict-clean: versions and CHANGES stay as they are.'),
}


@dataclass(frozen=True, order=True)
class Finding:
    code: str
    path: str
    """Path relative to the template (or a config entry)."""
    message: str
    proposal: str = ''
    """A decision that would resolve it, ready to paste into the config (YAML)."""

    @property
    def blocking(self) -> bool:
        return CODES[self.code][0]
