"""``tfmgr sanitize``: lint the images of a template (TF7xx), and fix what can be fixed.

``lint`` reports the content rules. ``fix`` rewrites the images whose problems have a safe
fix (and an unsafe one, with ``unsafe=True``), then updates the ``res`` blocks of
template_description.json that described the old grids, so that a reoriented or deobliqued
image does not contradict its metadata. Annexed images are replaced by regular files
(``datalad save`` annexes them again). Needs nibabel (``tfmanager[content]``).
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from pathlib import Path

from .tree import DirectoryTree
from .validate.core import Context, Issue, run_checks

#: Content rules sanitize reports (TF700 and TF701-TF710)
PREFIX = 'TF7'


def _context(root: Path) -> Context:
    return Context(tree=DirectoryTree(root, trusted=True), mode='strict', level='content')


def lint(root: str | os.PathLike) -> list[Issue]:
    """The image problems of the template at ``root`` (errors and warnings).

    Raises :class:`ImportError` when the images could not be checked (no nibabel).
    """
    issues = run_checks(_context(Path(root)))
    if any(i.code == 'TF700' for i in issues):
        raise ImportError('nibabel and numpy are needed to check images')
    return [i for i in issues if i.code.startswith(PREFIX) and i.severity != 'info']


def _write(path: Path, img) -> None:
    """Write ``img`` at ``path``, replacing the file (or the annex link) atomically."""
    tmp = path.parent / f'.tfmgr-{path.name}'
    img.to_filename(tmp)
    os.replace(tmp, path)


def _where(desc: dict, res: str, cohort: str | None, key: str) -> tuple | None:
    """The ``res`` block that describes ``key`` of a ``res``/``cohort`` image."""
    override = (((desc.get('cohort') or {}).get(cohort) or {}).get('res') or {}).get(res)
    if cohort is not None and isinstance(override, dict) and key in override:
        return ('cohort', cohort, 'res', res)
    block = (desc.get('res') or {}).get(res)
    if isinstance(block, dict) and key in block:
        return ('res', res)
    return None


def _block(desc: dict, where: tuple) -> dict:
    node = desc
    for part in where:
        node = node[part]
    return node


def fix(root: str | os.PathLike, unsafe: bool = False) -> tuple[dict[str, list[str]], list[str]]:
    """Fix the images of the template at ``root``.

    Returns ``({path: [codes fixed]}, [res blocks updated])``.
    """
    import nibabel as nb
    import numpy as np

    from . import images
    from .tables import dump_json
    from .validate.content import ATOL, nifti_files

    root = Path(root)
    ctx = _context(root)
    anatomical = {
        s for s, spec in ctx.ruleset.suffixes.items() if spec.get('group') == 'anatomical'
    }
    fixed: dict[str, list[str]] = {}
    grids: dict[tuple, list[tuple[list, list]]] = defaultdict(list)
    desc = ctx.description if isinstance(ctx.description, dict) else {}
    for path, f, local in list(nifti_files(ctx)):
        try:
            img = nb.load(local)
            if images.payload_problem(local, img):
                continue  # lint reports it (TF711)
            findings = images.inspect(img, f.suffix, f.suffix in anatomical)
        except Exception:  # lint reports it (TF711)
            continue
        result = images.apply(img, findings, unsafe=unsafe)
        old = images.grid(img)
        new = images.grid(result.image) if result.applied else old
        if result.applied:
            _write(root / path, result.image)
            fixed[path] = [x.code for x in result.applied]
        res = f.entities.get('res')
        if not res:
            continue
        for key in ('zooms', 'shape', 'origin'):
            where = _where(desc, res, f.entities.get('cohort'), key)
            if where:
                grids[(where, key)].append((old[key], new[key]))

    updated = []
    for (where, key), values in sorted(grids.items(), key=str):
        block = _block(desc, where)
        described = block[key]
        matched = all(np.allclose(described, old, atol=ATOL) for old, _ in values)
        moved = any(not np.allclose(old, new, atol=ATOL) for old, new in values)
        first = values[0][1]
        agree = all(np.allclose(new, first, atol=ATOL) for _, new in values)
        if matched and moved and agree:
            block[key] = first
            updated.append(f'{".".join(where)}.{key}: {described} -> {first}')
    if updated:
        (root / 'template_description.json').write_text(dump_json(desc))
    return fixed, updated


def summary(issues: list[Issue]) -> str:
    safe = sum(1 for i in issues if i.autofix == 'safe')
    unsafe = sum(1 for i in issues if i.autofix == 'unsafe')
    if not issues:
        return 'No problems.'
    parts = [f'{len(issues)} problem{"s" if len(issues) != 1 else ""}']
    if safe or unsafe:
        parts.append(
            f'{safe} fixable with --fix' + (f', {unsafe} more with --fix-unsafe' if unsafe else '')
        )
    return ': '.join(parts) + '.'


def as_json(issues: list[Issue], fixed: dict | None = None, updated: list | None = None) -> str:
    return json.dumps(
        {
            'issues': [i.as_dict() for i in issues],
            'fixed': fixed or {},
            'updated': updated or [],
        },
        indent=2,
    )
