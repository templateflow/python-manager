"""TF8xx: the Archive (the superdataset that holds every template)."""

from __future__ import annotations

import configparser
from collections.abc import Callable
from pathlib import Path

from .. import uris
from ..generate import collect_archive, templates_table
from ..ruleset import load_ruleset
from ..tree import DirectoryTree, Tree
from .core import Context, Issue
from .licenses import LICENSES_DIR, NOTICE_LICENSES, is_global, part_licenses

ATLASES_DIR = 'docs/atlases/'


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
    """TF801-TF808 on an Archive checkout (templates may be uninstalled subdatasets)."""
    root = Path(root)
    issues: list[Issue] = []
    templates = {p.name for p in template_dirs(root)}
    registered = submodules(root)

    for name in sorted(templates ^ registered):
        what = 'not registered as a subdataset' if name in templates else 'registered but absent'
        issues.append(_issue('TF802', name, f'{name} is {what}.', legacy))

    index = collect_archive(DirectoryTree(root / name) for name in sorted(templates))
    descriptions = index.descriptions

    labels = {n[4:] for n in templates}
    for path, target in index.targets:
        label, _, cohort = target.partition('+')
        if label not in labels:
            issues.append(
                _issue('TF803', path, f'{target}: no tpl-{label} in the Archive.', legacy)
            )
        elif cohort and cohort not in (descriptions.get(label, {}).get('cohort') or {}):
            issues.append(
                _issue('TF803', path, f'{target}: tpl-{label} has no cohort {cohort}.', legacy)
            )

    expected = templates_table(descriptions, index.atlases)
    current = root / 'templates.tsv'
    if not current.exists():
        issues.append(_issue('TF801', 'templates.tsv', 'Missing.', legacy))
    elif current.read_text() != expected:
        issues.append(_issue('TF801', 'templates.tsv', 'Out of date.', legacy))

    issues += check_renames(root, legacy)
    trees = [DirectoryTree(root / name) for name in sorted(templates)]
    installed = [tree for tree in trees if next(iter(tree.files()), None) is not None]
    # A registered template without a folder (TF802) is as unknown as an uninstalled one
    complete = len(installed) == len(trees) and registered <= templates
    issues += check_docs(root, installed, index.atlases, complete, legacy)
    return issues


def check_docs(
    root: Path,
    trees: list[Tree],
    atlases: dict[str, list[str]],
    complete: bool = True,
    legacy: bool = False,
) -> list[Issue]:
    """TF805-TF808: the Archive's ``docs/`` and the TemplateFlow URIs of the templates' pages.

    ``trees`` are the installed templates and ``atlases`` the atlas labels of each (by template
    label). When some templates are not installed or absent (``complete`` false), what no
    template uses cannot be told, and TF806 and TF808 report nothing of that kind.
    """
    issues: list[Issue] = []
    needed: dict[str, list[str]] = {}
    linked: set[str] = set()
    for tree in trees:
        ctx = Context(tree)
        for key in sorted(part_licenses(ctx)):
            if is_global(key):
                needed.setdefault(key, []).append(tree.name)
        for page in uris.pages(ctx.files):
            for uri in uris.find(tree.read_text(page) or ''):
                if uri.problem():
                    continue  # TF342
                target = root / uri.archive_path
                if uri.label and not any((root / f'tpl-{uri.label}').glob('*')):
                    continue  # not installed (or absent: TF803 does not apply to pages)
                if not (target.is_symlink() or target.is_file()):
                    message = f'{uri}: no such file in the Archive.'
                    issues.append(_issue('TF807', f'{tree.name}/{page}', message, legacy))
                elif not uri.label and uri.path.startswith(ATLASES_DIR):
                    linked.add(uri.path)

    texts = {p.stem for p in (root / LICENSES_DIR).glob('*.txt')}
    for key, users in sorted(needed.items()):
        if key not in texts:
            message = f'{key} is used by {", ".join(users)}, but its text is missing.'
            issues.append(_issue('TF805', f'{LICENSES_DIR}{key}.txt', message, legacy))
    for key in sorted(texts):
        if not is_global(key):
            why = 'names its copyright holder' if key in NOTICE_LICENSES else 'is not SPDX-listed'
            message = f'The text of {key} {why}: it belongs to the template that uses it.'
            issues.append(_issue('TF806', f'{LICENSES_DIR}{key}.txt', message, legacy))
        elif complete and key not in needed:
            message = f'{key} is not used by part of any template.'
            issues.append(_issue('TF806', f'{LICENSES_DIR}{key}.txt', message, legacy))

    if complete:
        holders: dict[str, list[str]] = {}
        for label, found in atlases.items():
            for atlas in found:
                holders.setdefault(atlas, []).append(label)
        for page in sorted((root / ATLASES_DIR).glob('*.md')):
            path = f'{ATLASES_DIR}{page.name}'
            n = len(holders.get(page.stem, []))
            if n < 2:
                held = 'no template holds it' if not n else 'one template holds it'
                message = f'{page.stem}: {held}; its description belongs to the template.'
                issues.append(_issue('TF808', path, message, legacy))
            if path not in linked:
                message = f'No template page points to it (tf::{path}).'
                issues.append(_issue('TF808', path, message, legacy))
    return issues


#: ``new_path`` keywords: removed but still served, and removed from S3
RENAME_KEYWORDS = ('n/a', 'purge')


def check_renames(root: Path, legacy: bool = False) -> list[Issue]:
    """TF804: the root renames table, which the template action writes."""
    table = root / 'renames.tsv'
    if not table.exists():
        return []

    def exists(path: str) -> bool:
        return (root / path).is_symlink() or (root / path).exists()

    def installed(template: str) -> bool:
        return (root / template).is_dir() and any((root / template).iterdir())

    return [
        _issue('TF804', 'renames.tsv', message, legacy)
        for message in renames_problems(table.read_text(), exists, installed)
    ]


def renames_problems(
    text: str,
    exists: Callable[[str], bool],
    installed: Callable[[str], bool] = lambda template: True,
) -> list[str]:
    r"""The problems of a root renames table (TF804), given its text.

    Two columns, ``old_path`` and ``new_path``, with paths that start with the template
    directory. ``new_path`` is the file's current path, ``n/a`` (removed from the
    template, still served) or ``purge`` (removed from S3). Old paths point at current
    names, never at other old paths.

    ``exists(path)`` says whether an Archive path is a current file. Old paths must not
    exist and new paths must, in the templates for which ``installed(template)`` is true
    (an uninstalled subdataset has no files to compare).

    >>> renames_problems('old_path\tnew_path\ntpl-A/x\ttpl-A/y\n', lambda path: True)
    ['row 2: tpl-A/x still exists.']
    """
    problems: list[str] = []
    lines = text.splitlines()
    if not lines or lines[0].split('\t') != ['old_path', 'new_path']:
        return ['The header must be old_path<TAB>new_path.']
    rows: dict[str, str] = {}
    for n, line in enumerate(lines[1:], start=2):
        cells = line.split('\t')
        if len(cells) != 2 or not all(cells):
            problems.append(f'row {n}: needs two non-empty cells.')
            continue
        old, new = cells
        if old in rows:
            problems.append(f'row {n}: {old} is listed twice.')
            continue
        rows[old] = new
        template = old.split('/')[0]
        if not template.startswith('tpl-') or '/' not in old:
            problems.append(f'row {n}: {old} does not start with a template directory.')
            continue
        if new not in RENAME_KEYWORDS and new.split('/')[0] != template:
            problems.append(f'row {n}: {new} is not a path in {template}, n/a or purge.')
            continue
        if not installed(template):
            continue
        if exists(old):
            problems.append(f'row {n}: {old} still exists.')
        if new not in RENAME_KEYWORDS and not exists(new):
            problems.append(f'row {n}: {new} does not exist.')
    for old, new in rows.items():
        if new in rows:
            problems.append(f'{old}: points at {new}, which is itself an old path.')
    return problems
