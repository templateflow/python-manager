"""The decisions of a migration (``migrate/config/<version>.yaml``), checked before use."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path

import jsonschema
import yaml

from ..ruleset import load_ruleset
from ..validate.names import VERSION_LABEL

CONFIG_DIR = files('tfmanager.migrate') / 'config'
NAME_KEYS = ('suffix', 'extension')


class ConfigError(ValueError):
    """A config that breaks its schema or contradicts itself."""


@dataclass(frozen=True)
class Rename:
    """A decision about files of one template (``renames``)."""

    id: str
    template: str
    match: dict
    count: int
    why: str
    set: dict = field(default_factory=dict)
    remove: bool = False

    def matches(self, entities: dict, suffix: str | None, extension: str) -> bool:
        have = {**entities, 'suffix': suffix, 'extension': extension}
        for key, want in self.match.items():
            value = have.get(key)
            if want is None and value is not None:
                return False
            if isinstance(want, str) and value != want:
                return False
            if isinstance(want, list) and value not in want:
                return False
        return True


@dataclass(frozen=True)
class Edit:
    """Fields to set or remove in a JSON file of one template, after the renames (``edits``)."""

    id: str
    template: str
    path: str
    """The file's new name, relative to the template."""
    why: str
    set: dict = field(default_factory=dict)
    remove: tuple[str, ...] = ()

    def apply(self, data: dict) -> dict:
        out = {k: v for k, v in data.items() if k not in self.remove}
        out.update(self.set)
        return out


@dataclass(frozen=True)
class Config:
    version: str
    policies: dict
    atlas_labels: tuple[dict, ...] = ()
    renames: tuple[Rename, ...] = ()
    res_assign: dict = field(default_factory=dict)
    """``tpl-<label>/<path>`` -> ``{'res': key, 'why': ...}``."""
    gitattributes: str = ''
    edits: tuple[Edit, ...] = ()
    digest: str = ''

    def atlas_label(self, template: str, label: str) -> str | None:
        for item in self.atlas_labels:
            if item['template'] == template and item['from'] == label:
                return item['to']
        return None

    def renames_for(self, template: str) -> list[Rename]:
        return [r for r in self.renames if r.template == template]

    def edits_for(self, template: str) -> list[Edit]:
        return [e for e in self.edits if e.template == template]

    def assigned(self, template: str) -> dict[str, str]:
        prefix = f'{template}/'
        return {
            path.removeprefix(prefix): item['res']
            for path, item in self.res_assign.items()
            if path.startswith(prefix)
        }


def _schema() -> dict:
    return json.loads((CONFIG_DIR / 'schema.json').read_text())


def _check(data: dict) -> list[str]:
    """Problems a schema cannot see."""
    rs = load_ruleset()
    extensions = {e for suffix in rs.suffixes.values() for e in suffix['extensions']}
    problems = []
    seen = set()
    for item in data.get('atlas_labels', []):
        key = (item['template'], item['from'])
        if key in seen:
            problems.append(f'atlas_labels: {item["from"]} listed twice for {item["template"]}.')
        seen.add(key)
        to = item['to']
        if not rs.entities['atlas'].valid(to) or not to[:1].isupper() or VERSION_LABEL.match(to):
            problems.append(f'atlas_labels: {to!r} is not an atlas name.')
    froms = {(i['template'], i['from']) for i in data.get('atlas_labels', [])}
    for item in data.get('atlas_labels', []):
        if (item['template'], item['to']) in froms:
            problems.append(f'atlas_labels: {item["to"]} is renamed again (a chain).')
    for part in ('renames', 'edits'):
        ids = [r['id'] for r in data.get(part, [])]
        for dup in sorted({i for i in ids if ids.count(i) > 1}):
            problems.append(f'{part}: the id {dup} is used twice.')
    for item in data.get('edits', []):
        both = set(item.get('set', {})) & set(item.get('remove', []))
        if both:
            problems.append(f'edits {item["id"]}: sets and removes {", ".join(sorted(both))}.')
    for item in data.get('renames', []):
        for part in ('match', 'set'):
            for key, value in item.get(part, {}).items():
                if key in NAME_KEYS:
                    # A name always keeps a suffix and an extension (null: the schema says no)
                    if part == 'set' and key == 'suffix' and value not in rs.suffixes:
                        problems.append(f'renames {item["id"]}: unknown suffix {value!r}.')
                    if part == 'set' and key == 'extension' and value not in extensions:
                        problems.append(f'renames {item["id"]}: unknown extension {value!r}.')
                    continue
                entity = rs.entities.get(key)
                if entity is None:
                    problems.append(f'renames {item["id"]}: unknown entity {key!r}.')
                elif part == 'set' and value is not None and not entity.valid(value):
                    problems.append(f'renames {item["id"]}: {key}-{value} is not valid.')
    return problems


def load_config(path: str | Path | None = None, version: str = '2.0.0') -> Config:
    """Load and check a config (by default, the one shipped for ``version``)."""
    text = Path(path).read_text() if path else (CONFIG_DIR / f'{version}.yaml').read_text()
    data = yaml.safe_load(text)
    try:
        jsonschema.validate(data, _schema())
    except jsonschema.ValidationError as exc:
        where = '/'.join(str(p) for p in exc.absolute_path)
        raise ConfigError(f'{where or "config"}: {exc.message}') from exc
    problems = _check(data)
    if problems:
        raise ConfigError('\n'.join(problems))
    return Config(
        version=data['version'],
        policies=data['policies'],
        atlas_labels=tuple(data.get('atlas_labels', [])),
        renames=tuple(
            Rename(
                id=r['id'],
                template=r['template'],
                match=r['match'],
                count=r['count'],
                why=r['why'],
                set=r.get('set', {}),
                remove=r.get('remove', False),
            )
            for r in data.get('renames', [])
        ),
        res_assign=dict(data.get('res_assign', {})),
        gitattributes=data.get('gitattributes', ''),
        edits=tuple(
            Edit(
                id=e['id'],
                template=e['template'],
                path=e['path'],
                why=e['why'],
                set=e.get('set', {}),
                remove=tuple(e.get('remove', ())),
            )
            for e in data.get('edits', [])
        ),
        digest=hashlib.sha256(text.encode()).hexdigest(),
    )


def proposal(template: str, match: dict, count: int, n: int = 1) -> str:
    """A ``renames`` entry to fill in, for files no rule covers (M101).

    >>> print(proposal('tpl-X', {'suffix': 'roi', 'extension': '.shape.gii'}, 4), end='')
    - id: X-1
      template: tpl-X
      match: {suffix: "roi", extension: ".shape.gii"}
      set: {}  # the new entities, suffix or extension (or remove: true)
      count: 4
      why: ...
    """
    body = ', '.join(f'{k}: {json.dumps(v)}' for k, v in match.items())
    ident = re.sub(r'[^A-Za-z0-9-]', '-', template.removeprefix('tpl-'))
    return (
        f'- id: {ident}-{n}\n  template: {template}\n  match: {{{body}}}\n'
        '  set: {}  # the new entities, suffix or extension (or remove: true)\n'
        f'  count: {count}\n  why: ...\n'
    )
