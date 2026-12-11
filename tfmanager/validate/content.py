"""TF7xx: image content (``--level content``; needs nibabel and the annexed data)."""

from __future__ import annotations

from .core import Context, check
from .tables import lookup_for, read

ATOL = 1e-3
RTOL = 1e-5
GRID_KEYS = ('zooms', 'shape', 'origin')


def effective_grid(description: dict | None, res: str, cohort: str | None) -> dict | None:
    """The grid of ``res-<res>``: the template's block, with the cohort's fields over it.

    >>> desc = {'res': {'1': {'zooms': [1, 1, 1], 'shape': [9, 9, 9], 'origin': [0, 0, 0]}},
    ...         'cohort': {'2': {'res': {'1': {'origin': [1, 2, 3]}}}}}
    >>> effective_grid(desc, '1', '2')['origin'], effective_grid(desc, '1', None)['origin']
    ([1, 2, 3], [0, 0, 0])
    """
    desc = description if isinstance(description, dict) else {}
    grid = dict((desc.get('res') or {}).get(res) or {})
    if cohort is not None:
        override = (((desc.get('cohort') or {}).get(cohort) or {}).get('res') or {}).get(res)
        grid.update(override or {})
    return grid or None


def _close(described, actual) -> bool:
    """``numpy.allclose(described, actual, atol=ATOL)``, without numpy."""
    try:
        return len(described) == len(actual) and all(
            abs(d - a) <= ATOL + RTOL * abs(a) for d, a in zip(described, actual, strict=True)
        )
    except TypeError:
        return False


def grid_mismatch(described: dict | None, actual: dict) -> list[str]:
    """The keys (zooms, shape, origin) where an image's grid and its ``res`` block differ.

    >>> grid_mismatch({'zooms': [1, 1, 1], 'origin': [0, 0, 0]},
    ...               {'zooms': [1.0004, 1, 1], 'shape': [9, 9, 9], 'origin': [0, 0.5, 0]})
    ['origin']
    """
    return [
        key
        for key in GRID_KEYS
        if described
        and key in described
        and not (isinstance(described[key], list) and _close(described[key], actual[key]))
    ]


def nifti_files(ctx: Context):
    """``(path, parsed name, local path)`` of the NIfTI images whose content is available."""
    for path, f in ctx.bids_files.items():
        if f.extension not in ('.nii.gz', '.nii'):
            continue
        local = ctx.tree.local_path(path)
        if local is not None:
            yield path, f, local


def gifti_arrays(path) -> list[tuple[str, str]]:
    """``(Intent, DataType)`` of each DataArray of a GIFTI file, read from its XML.

    >>> from io import BytesIO
    >>> gifti_arrays(BytesIO(b'<GIFTI><DataArray Intent="NIFTI_INTENT_LABEL" '
    ...                      b'DataType="NIFTI_TYPE_UINT8"><Data/></DataArray></GIFTI>'))
    [('NIFTI_INTENT_LABEL', 'NIFTI_TYPE_UINT8')]
    """
    from xml.etree.ElementTree import iterparse

    arrays = []
    for event, elem in iterparse(path, events=('start', 'end')):
        if event == 'start' and elem.tag == 'DataArray':
            arrays.append((elem.get('Intent', ''), elem.get('DataType', '')))
        elif event == 'end' and elem.tag == 'DataArray':
            elem.clear()
    return arrays


@check('content')
def check_gifti_labels(ctx: Context):
    """TF716: label files (``.label.gii``) store labels as NIFTI_TYPE_INT32 (GIFTI 1.0, 13.3)."""
    for path, f in ctx.bids_files.items():
        if f.extension != '.label.gii':
            continue
        local = ctx.tree.local_path(path)
        if local is None:
            continue
        try:
            arrays = gifti_arrays(local)
        except Exception as exc:  # any reading error is the file's problem
            ctx.report('TF716', path, f'Unreadable XML: {type(exc).__name__}: {exc}'[:300])
            continue
        wrong = [
            f'DataArray {i}: {intent or "no Intent"}, {dtype or "no DataType"}'
            for i, (intent, dtype) in enumerate(arrays, 1)
            if (intent, dtype) != ('NIFTI_INTENT_LABEL', 'NIFTI_TYPE_INT32')
        ]
        if not arrays:
            ctx.report('TF716', path, 'No DataArray.')
        elif wrong:
            ctx.report('TF716', path, '; '.join(wrong[:3]) + '.')


@check('content')
def check_images(ctx: Context):
    """TF701-TF715: headers against the res block, storage, and segmentation values."""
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
        grid = effective_grid(ctx.description, res, f.entities.get('cohort')) if res else None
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
