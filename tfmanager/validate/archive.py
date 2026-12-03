"""TF8xx: the Archive (the superdataset that holds every template)."""

from __future__ import annotations

import configparser
import json
from pathlib import Path

from ..generate import templates_table
from ..naming import parse
from ..ruleset import load_ruleset
from ..tree import DirectoryTree, visible
from .core import Issue


def _issue(code: str, path: str | None, message: str, legacy: bool) -> Issue:
    rule = load_ruleset().rule(code)
    return Issue(
        code=code,
        slug=rule.slug,
        severity=rule.legacy if legacy else rule.severity,
        message=message,
        path=path,
    )


def submodules(root: Path) -> set[str]:
    gitmodules = root / '.gitmodules'
    if not gitmodules.exists():
        return set()
    parser = configparser.ConfigParser()
    parser.read(gitmodules)
    return {parser[s]['path'] for s in parser.sections() if 'path' in parser[s]}


def template_dirs(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith('tpl-'))


def check_archive(root: str | Path, legacy: bool = False) -> list[Issue]:
    """TF801-TF804 on an Archive checkout (templates may be uninstalled subdatasets)."""
    root = Path(root)
    issues: list[Issue] = []
    templates = {p.name for p in template_dirs(root)}
    registered = submodules(root)

    for name in sorted(templates ^ registered):
        what = 'not registered as a subdataset' if name in templates else 'registered but absent'
        issues.append(_issue('TF802', name, f'{name} is {what}.', legacy))

    descriptions = {}
    atlases: dict[str, list[str]] = {}
    targets: list[tuple[str, str]] = []
    for name in sorted(templates):
        tree = DirectoryTree(root / name)
        data = tree.read_bytes('template_description.json')
        if data is None:
            continue
        try:
            descriptions[name[4:]] = json.loads(data)
        except ValueError:
            continue
        for path in visible(tree.files()):
            f = parse(path)
            if 'atlas' in f.entities:
                atlases.setdefault(name[4:], [])
                if f.entities['atlas'] not in atlases[name[4:]]:
                    atlases[name[4:]].append(f.entities['atlas'])
            if f.suffix == 'xfm':
                for key in ('from', 'to'):
                    if key in f.entities:
                        targets.append((f'{name}/{path}', f.entities[key]))

    labels = {n[4:] for n in templates}
    for path, target in targets:
        label, _, cohort = target.partition('+')
        if label not in labels:
            issues.append(
                _issue('TF803', path, f'{target}: no tpl-{label} in the Archive.', legacy)
            )
        elif cohort and cohort not in (descriptions.get(label, {}).get('cohort') or {}):
            issues.append(
                _issue('TF803', path, f'{target}: tpl-{label} has no cohort {cohort}.', legacy)
            )

    expected = templates_table(descriptions, atlases)
    current = root / 'templates.tsv'
    if not current.exists():
        issues.append(_issue('TF801', 'templates.tsv', 'Missing.', legacy))
    elif current.read_text() != expected:
        issues.append(_issue('TF801', 'templates.tsv', 'Out of date.', legacy))

    issues += check_renames(root, legacy)
    return issues


#: ``new_path`` keywords: removed but still served, and removed from S3
RENAME_KEYWORDS = ('n/a', 'purge')


def check_renames(root: Path, legacy: bool = False) -> list[Issue]:
    """TF804: the root renames table, which the template action writes.

    Two columns, ``old_path`` and ``new_path``, with paths that start with the template
    directory. ``new_path`` is the file's current path, ``n/a`` (removed from the
    template, still served) or ``purge`` (removed from S3). Old paths point at current
    names, never at other old paths.
    """
    table = root / 'renames.tsv'
    if not table.exists():
        return []
    issues = []

    def report(message):
        issues.append(_issue('TF804', 'renames.tsv', message, legacy))

    lines = table.read_text().splitlines()
    if not lines or lines[0].split('\t') != ['old_path', 'new_path']:
        report('The header must be old_path<TAB>new_path.')
        return issues
    rows: dict[str, str] = {}
    for n, line in enumerate(lines[1:], start=2):
        cells = line.split('\t')
        if len(cells) != 2 or not all(cells):
            report(f'row {n}: needs two non-empty cells.')
            continue
        old, new = cells
        if old in rows:
            report(f'row {n}: {old} is listed twice.')
            continue
        rows[old] = new
        template = old.split('/')[0]
        if not template.startswith('tpl-') or '/' not in old:
            report(f'row {n}: {old} does not start with a template directory.')
            continue
        if new not in RENAME_KEYWORDS and new.split('/')[0] != template:
            report(f'row {n}: {new} is not a path in {template}, n/a or purge.')
            continue
        installed = (root / template).is_dir() and any((root / template).iterdir())
        if not installed:
            continue
        if (root / old).is_symlink() or (root / old).exists():
            report(f'row {n}: {old} still exists.')
        if new not in RENAME_KEYWORDS and not ((root / new).is_symlink() or (root / new).exists()):
            report(f'row {n}: {new} does not exist.')
    for old, new in rows.items():
        if new in rows:
            report(f'{old}: points at {new}, which is itself an old path.')
    return issues
