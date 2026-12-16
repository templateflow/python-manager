"""Integrity of the rule set."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tfmanager.ruleset import SCHEMA_DIR, load_ruleset

PACKAGE = Path(__file__).parents[1]


def test_entity_order_is_pinned():
    """The order derived from BIDS 1.11.0 (plus from/to/mode/stat before desc)."""
    assert load_ruleset().order == (
        'tpl', 'cohort', 'inv', 'hemi', 'space', 'atlas', 'seg', 'scale', 'res', 'den',
        'label', 'from', 'to', 'mode', 'stat', 'desc',
    )  # fmt: skip


def test_codes_used_are_defined():
    rules = load_ruleset().rules
    used = set()
    sources = [*(PACKAGE / 'validate').glob('*.py'), PACKAGE / 'images.py']
    for source in [*sources, PACKAGE / 'contribution.py']:
        used |= set(re.findall(r"'(TF[0-9]{3})'", source.read_text()))
    assert used - set(rules) == set()
    schema = (SCHEMA_DIR / 'template_description.schema.json').read_text()
    used |= set(re.findall(r'"x-tf-code": "(TF[0-9]{3})"', schema))
    # Every rule is implemented somewhere
    assert set(rules) - used == set()


def test_rules_are_documented():
    for code, rule in load_ruleset().rules.items():
        assert re.fullmatch(r'TF[1-9][0-9]{2}', code)
        assert re.fullmatch(r'[a-z0-9-]+', rule.slug)
        assert rule.severity in ('error', 'warning', 'info')
        assert rule.legacy in ('error', 'warning', 'info')
        assert rule.summary.endswith('.') and rule.fix
        assert '—' not in rule.summary + rule.fix and '–' not in rule.summary + rule.fix
    slugs = [r.slug for r in load_ruleset().rules.values()]
    assert len(slugs) == len(set(slugs))


def test_bids_suffixes_exist_in_bids():
    rs = load_ruleset()
    bids = {v['value'] for v in rs.bids['objects']['suffixes'].values()}
    declared = {s for s, spec in rs.suffixes.items() if spec['bids']}
    assert declared - bids == set()
    # TemplateFlow-only suffixes do not shadow BIDS ones
    assert {s for s, spec in rs.suffixes.items() if not spec['bids']} & bids == set()


def test_entities_exist_in_bids():
    rs = load_ruleset()
    bids_keys = {v['name'] for v in rs.bids['objects']['entities'].values()}
    assert set(rs.entities) - bids_keys == {'from', 'to', 'mode', 'stat'}


def test_description_schema_is_valid():
    from jsonschema import Draft202012Validator

    Draft202012Validator.check_schema(load_ruleset().description_schema)


def test_vendored_bids_schema_matches_bidsschematools():
    bst = pytest.importorskip('bidsschematools.schema')
    vendored = json.loads((SCHEMA_DIR / 'bids-1.11.0.json').read_text())
    bundled = bst.load_schema()
    assert bundled['bids_version'] == vendored['bids_version'] == '1.11.0'
    assert bundled['objects']['entities'] == vendored['objects']['entities']
    assert list(bundled['rules']['entities']) == vendored['rules']['entities']
    assert bundled['objects']['suffixes'] == vendored['objects']['suffixes']
