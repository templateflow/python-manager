"""docs/migration.rst documents every code of a migration plan, and no other."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tfmanager.migrate import content, findings, names, res

PAGE = Path(__file__).parents[2] / 'docs' / 'migration.rst'
CODE = re.compile(r'\b(R\d{2}|T\d{2}|M\d{3})\b')
ENTRY = re.compile(r'^``(R\d{2}|T\d{2}|M\d{3})``', re.MULTILINE)


def registry() -> set[str]:
    """The codes a plan can report: rename rules, transforms and findings."""
    rules = {code for code, _, _ in names.RULES} | set(names.OTHER_RULES) | set(res.RULES)
    return rules | set(content.TRANSFORMS) | set(findings.CODES)


@pytest.fixture(scope='module')
def page() -> str:
    if not PAGE.exists():
        pytest.skip('docs/ is not here (an installed tfmanager)')
    return PAGE.read_text()


def test_every_code_has_an_entry(page):
    entries = ENTRY.findall(page)
    assert sorted(set(entries)) == sorted(registry())
    assert len(entries) == len(set(entries)), 'a code has two entries'


def test_entries_in_order(page):
    entries = ENTRY.findall(page)
    for kind in 'RTM':
        own = [c for c in entries if c[0] == kind]
        assert own == sorted(own)


def test_no_unknown_code(page):
    assert set(CODE.findall(page)) <= registry()
