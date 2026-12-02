"""TF7xx: image content (``--level content``; needs nibabel and the annexed data)."""

from __future__ import annotations

from .core import Context, check
from .tables import lookup_for, read

ATOL = 1e-3


def _grid(ctx: Context, res: str, cohort: str | None) -> dict | None:
    desc = ctx.description or {}
    grid = dict((desc.get('res') or {}).get(res) or {})
    if cohort is not None:
        override = (((desc.get('cohort') or {}).get(cohort) or {}).get('res') or {}).get(res)
        grid.update(override or {})
    return grid or None


def grid_mismatch(described: dict | None, actual: dict) -> list[str]:
    """The keys (zooms, shape, origin) where an image's grid and its ``res`` block differ."""
    import numpy as np

    return [
        key
        for key in ('zooms', 'shape', 'origin')
        if described
        and key in described
        and not (
            isinstance(described[key], list)
            and len(described[key]) == len(actual[key])
            and np.allclose(described[key], actual[key], atol=ATOL)
        )
    ]


def nifti_files(ctx: Context):
    """``(path, parsed name, local path)`` of the NIfTI images whose content is available."""
    for path, f in ctx.bids_files.items():
        if f.extension not in ('.nii.gz', '.nii'):
            continue
        local = ctx.tree.local_path(path)
        if local is not None:
            yield path, f, local


@check('content')
def check_images(ctx: Context):
    """TF701-TF710: headers against the res block, storage, and segmentation values."""
    try:
        import nibabel as nb
        import numpy as np

        from .. import images
    except ImportError:  # pragma: no cover
        ctx.report('TF700', None, 'Install tfmanager[content] to check image content.')
        return

    anatomical = {
        s for s, spec in ctx.ruleset.suffixes.items() if spec.get('group') == 'anatomical'
    }
    for path, f, local in nifti_files(ctx):
        try:
            img = nb.load(local)
            problem = images.payload_problem(local, img)
            if problem is None:
                findings = images.inspect(img, f.suffix, f.suffix in anatomical)
        except Exception as exc:  # any reading error is the file's problem
            problem = f'{type(exc).__name__}: {exc}'
        if problem is not None:
            ctx.report('TF711', path, problem[:300])
            continue
        for finding in findings:
            ctx.report(finding.code, path, finding.message, autofix=finding.fix)

        res = f.entities.get('res')
        grid = _grid(ctx, res, f.entities.get('cohort')) if res else None
        actual = images.grid(img)
        for key in grid_mismatch(grid, actual):
            ctx.report('TF701', path, f'{key} {actual[key]} (res-{res} says {grid[key]}).')

        if f.suffix == 'probseg':
            if len(img.shape) == 4 and 'label' not in f.entities:
                table = lookup_for(ctx, f)
                rows = len(read(ctx, table.path).rows) if table else None
                if rows is not None and rows != img.shape[3]:
                    ctx.report(
                        'TF706', path, f'{img.shape[3]} volumes, {rows} rows in {table.path}.'
                    )
            continue
        if f.suffix != 'dseg':
            continue

        data = np.asanyarray(img.dataobj)
        if not np.issubdtype(data.dtype, np.integer) and not np.all(np.mod(data, 1) == 0):
            ctx.report('TF704', path, f'Non-integer values ({data.dtype}).')
            continue
        table = lookup_for(ctx, f)
        if table is None:
            continue
        lookup = read(ctx, table.path)
        if lookup is None or 'index' not in lookup.columns:
            continue
        indices = {int(v) for v in lookup.column('index') if v.isdigit()}
        values = {int(v) for v in np.unique(data)} - {0}
        if values - indices:
            ctx.report(
                'TF705',
                path,
                f'Labels without rows in {table.path}: {sorted(values - indices)[:10]}.',
            )
        if indices - values - {0}:
            absent = sorted(indices - values - {0})[:10]
            ctx.report('TF705', path, f'Rows of {table.path} absent from the image: {absent}.')
