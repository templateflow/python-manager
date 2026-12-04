"""The TemplateFlow rule set: naming, layout, metadata and validation rules.

The rule set is data (``tfmanager/schema/*.yaml`` and ``template_description.schema.json``),
so the validator and the documentation read the same source. Facts that come from BIDS
(entity order, suffix definitions) are read from a vendored copy of the BIDS schema, pinned
to the version TemplateFlow follows.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files

import yaml

SCHEMA_DIR = files('tfmanager') / 'schema'

#: The TemplateFlow version this rule set describes
TEMPLATEFLOW_VERSION = '2.0.0'

#: Formats of entity values (BIDS ``objects.formats``)
FORMATS = {
    'index': r'^[0-9]+$',
    'label': r'^[0-9a-zA-Z+]+$',
}


@dataclass(frozen=True)
class Rule:
    code: str
    slug: str
    severity: str
    legacy: str
    summary: str
    fix: str = ''


@dataclass(frozen=True)
class Entity:
    key: str
    """Key in file names (``res``)."""
    name: str
    """BIDS name (``resolution``)."""
    query: str
    """Argument of ``templateflow.api.get()``."""
    value_pattern: str
    """Regular expression a TemplateFlow value must match (anchored)."""
    client: str
    """Regular expression the Python client reads (unanchored, applied to the value)."""
    dtype: str = 'str'
    enum: tuple[str, ...] = ()
    format: str = ''
    """``index`` or ``label`` (empty when the entity has its own ``pattern``)."""

    def valid(self, value: str) -> bool:
        if self.enum:
            return value in self.enum
        return re.fullmatch(self.value_pattern, value) is not None

    def queryable(self, value: str) -> bool:
        return re.fullmatch(self.client, value) is not None

    def padded(self, value: str) -> bool:
        """Whether ``value`` is an index with leading zeros (``01``)."""
        return self.format == 'index' and len(value) > 1 and value.startswith('0')


@dataclass(frozen=True)
class RuleSet:
    version: str
    bids_version: str
    order: tuple[str, ...]
    entities: dict[str, Entity]
    suffixes: dict[str, dict]
    """Suffix -> {'group': ..., 'extensions': [...], 'bids': bool, 'description': ...}."""
    legacy_pairs: frozenset[tuple[str, str]]
    files: dict
    rules: dict[str, Rule]
    description_schema: dict
    bids: dict = field(repr=False, default_factory=dict)

    @property
    def extensions(self) -> set[str]:
        return {ext for spec in self.suffixes.values() for ext in spec['extensions']}

    def rule(self, code: str) -> Rule:
        return self.rules[code]


def _load_yaml(name: str) -> dict:
    return yaml.safe_load((SCHEMA_DIR / name).read_text())


def load_bids_schema(version: str) -> dict:
    """Load the vendored BIDS schema of ``version`` (``schema/bids-<version>.json``).

    The copy is the ``schema.json`` published with the BIDS release; a test checks it
    against the one bundled by ``bidsschematools``.
    """
    path = SCHEMA_DIR / f'bids-{version}.json'
    data = json.loads(path.read_text())
    if data.get('bids_version') != version:
        raise RuntimeError(f'{path} is BIDS {data.get("bids_version")}, expected {version}')
    return data


def _entity_order(bids: dict, keys: set[str], inserts: list[dict]) -> tuple[str, ...]:
    names = [bids['objects']['entities'][k]['name'] for k in bids['rules']['entities']]
    order = [n for n in names if n in keys]
    for insert in inserts:
        at = order.index(insert['before'])
        order[at:at] = [e for e in insert['entities'] if e in keys]
    return tuple(order)


@cache
def load_ruleset() -> RuleSet:
    """Load (once) the rule set shipped with tfmanager."""
    ent_spec = _load_yaml('entities.yaml')
    bids = load_bids_schema(ent_spec['bids_version'])
    # Key in file names -> BIDS name of the entity (res -> resolution)
    bids_names = {v['name']: k for k, v in bids['objects']['entities'].items()}

    entities = {}
    for key, spec in ent_spec['entities'].items():
        fmt = '' if 'pattern' in spec else spec.get('format', 'label')
        pattern = spec['pattern'] if 'pattern' in spec else FORMATS[fmt]
        entities[key] = Entity(
            key=key,
            name=bids_names.get(key, key),
            query=spec['query'],
            value_pattern=pattern,
            client=spec['client'],
            dtype=spec.get('dtype', 'str'),
            enum=tuple(spec.get('enum', ())),
            format=fmt,
        )
    order = _entity_order(bids, set(entities), ent_spec.get('inserts', []))
    missing = set(entities) - set(order)
    if missing:
        raise RuntimeError(f'Entities without a position in the order: {sorted(missing)}')

    suf_spec = _load_yaml('suffixes.yaml')
    suffixes: dict[str, dict] = {}
    for group, spec in suf_spec['groups'].items():
        items = spec['suffixes']
        if isinstance(items, list):
            items = {s: None for s in items}
        for suffix, description in items.items():
            if suffix in suffixes:
                raise RuntimeError(f'Suffix {suffix} listed twice')
            suffixes[suffix] = {
                'group': group,
                'extensions': list(spec['extensions']),
                'bids': bool(spec.get('bids', False)),
                'description': description,
            }
    for item in suf_spec.get('more_extensions', []):
        if item['extension'] in suffixes[item['suffix']]['extensions']:
            raise RuntimeError(f'{item["suffix"]} already takes {item["extension"]}')
        suffixes[item['suffix']]['extensions'].append(item['extension'])
    legacy_pairs = frozenset(
        (item['suffix'], item['extension']) for item in suf_spec.get('legacy', [])
    )

    rules = {}
    for code, spec in _load_yaml('rules.yaml').items():
        rules[code] = Rule(
            code=code,
            slug=spec['slug'],
            severity=spec['severity'],
            legacy=spec.get('legacy', spec['severity']),
            summary=spec['summary'],
            fix=spec.get('fix', ''),
        )

    description_schema = json.loads((SCHEMA_DIR / 'template_description.schema.json').read_text())

    return RuleSet(
        version=TEMPLATEFLOW_VERSION,
        bids_version=ent_spec['bids_version'],
        order=order,
        entities=entities,
        suffixes=suffixes,
        legacy_pairs=legacy_pairs,
        files=_load_yaml('files.yaml'),
        rules=rules,
        description_schema=description_schema,
        bids=bids,
    )
