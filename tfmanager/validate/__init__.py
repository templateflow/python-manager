"""Validate TemplateFlow templates against the rule set.

>>> from tfmanager.validate import validate_template
>>> from tfmanager.tree import MappingTree
>>> issues = validate_template(MappingTree('tpl-X', {'tpl-X_T1w.nii.gz': None}), mode='strict')
>>> sorted({i.code for i in issues})[:4]
['TF111', 'TF302', 'TF340', 'TF504']
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ..ruleset import load_ruleset
from ..tree import DirectoryTree, Tree, ZipTree
from .archive import check_archive
from .core import Context, Issue, is_legacy, run_checks
from .report import render, summary

__all__ = [
    'Issue',
    'check_archive',
    'render',
    'summary',
    'validate_path',
    'validate_template',
]


def validate_template(tree: Tree, mode: str = 'auto', level: str = 'metadata') -> list[Issue]:
    """Validate one template.

    Parameters
    ----------
    tree
        The template's files.
    mode
        ``strict`` (TemplateFlow 2.0), ``legacy`` (naming problems are warnings), or ``auto``
        (``legacy`` if the template's TemplateFlowVersion is older than 2.0.0).
    level
        ``names``, ``metadata`` (default) or ``content`` (opens images; needs their data).

    """
    return run_checks(Context(tree=tree, mode=mode, level=level))


def trees(path: str | os.PathLike, trusted: bool = False) -> list[Tree]:
    """Templates at ``path``: a template directory, an Archive checkout, or a skeleton zip."""
    path = Path(path)
    if path.is_file() and path.suffix == '.zip':
        return ZipTree.templates(path)
    if path.name.startswith('tpl-'):
        return [DirectoryTree(path, trusted=trusted)]
    found = sorted(p for p in path.iterdir() if p.is_dir() and p.name.startswith('tpl-'))
    # Uninstalled subdatasets are empty directories
    return [DirectoryTree(p, trusted=trusted) for p in found if any(p.iterdir())]


def archive_is_legacy(root: Path, mode: str) -> bool:
    """Archive checks follow the root dataset_description.json in ``auto`` mode."""
    if mode != 'auto':
        return mode == 'legacy'
    try:
        description = json.loads((root / 'dataset_description.json').read_text())
    except (OSError, ValueError):
        return True
    return is_legacy(description if isinstance(description, dict) else None)


def validate_path(
    path: str | os.PathLike,
    mode: str = 'auto',
    level: str = 'metadata',
    archive: bool | None = None,
    trusted: bool = False,
) -> tuple[list[Issue], dict]:
    """Validate the templates at ``path`` (and the Archive, if ``path`` is one)."""
    path = Path(path)
    issues: list[Issue] = []
    modes = set()
    for tree in trees(path, trusted=trusted):
        ctx = Context(tree=tree, mode=mode, level=level)
        modes.add(ctx.mode)
        issues += run_checks(ctx)
    is_archive = (
        path.is_dir() and (path / '.gitmodules').exists() and not path.name.startswith('tpl-')
    )
    if archive or (archive is None and is_archive):
        issues += check_archive(path, legacy=archive_is_legacy(path, mode))
    meta = {
        'ruleset': load_ruleset().version,
        'bids': load_ruleset().bids_version,
        'mode': '/'.join(sorted(modes)) or mode,
        'level': level,
    }
    return issues, meta
