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


@check('content')
def check_images(ctx: Context):
    """TF701-TF706: headers against the res block; segmentation values against tables."""
    try:
        import nibabel as nb
        import numpy as np
    except ImportError:  # pragma: no cover
        ctx.report('TF700', None, 'Install tfmanager[content] to check image content.')
        return

    for path, f in ctx.bids_files.items():
        if f.extension not in ('.nii.gz', '.nii'):
            continue
        local = ctx.tree.local_path(path)
        if local is None:
            continue
        img = nb.load(local)
        hdr = img.header

        sform, scode = hdr.get_sform(coded=True)
        qform, qcode = hdr.get_qform(coded=True)
        if scode == 0 and qcode == 0:
            ctx.report('TF702', path, 'Neither sform nor qform is set.')
        elif scode and qcode and not np.allclose(sform, qform, atol=ATOL):
            ctx.report('TF702', path, 'sform and qform disagree.')

        res = f.entities.get('res')
        grid = _grid(ctx, res, f.entities.get('cohort')) if res else None
        if grid:
            zooms = [float(z) for z in hdr.get_zooms()[:3]]
            shape = list(img.shape[:3])
            origin = [float(o) for o in img.affine[:3, 3]]
            for key, value in (('zooms', zooms), ('shape', shape), ('origin', origin)):
                if key in grid and not np.allclose(grid[key], value, atol=ATOL):
                    ctx.report('TF701', path, f'{key} {value} (res-{res} says {grid[key]}).')

        if f.suffix not in ('dseg', 'probseg'):
            continue
        data = np.asanyarray(img.dataobj)
        if f.suffix == 'probseg':
            low, high = float(np.nanmin(data)), float(np.nanmax(data))
            if low < -ATOL or high > 1 + ATOL:
                ctx.report('TF703', path, f'Values in [{low:g}, {high:g}].')
            if data.ndim == 4 and 'label' not in f.entities:
                table = lookup_for(ctx, f)
                rows = len(read(ctx, table.path).rows) if table else None
                if rows is not None and rows != data.shape[3]:
                    ctx.report(
                        'TF706', path, f'{data.shape[3]} volumes, {rows} rows in {table.path}.'
                    )
            continue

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
