"""Problems of NIfTI images (TF702-TF715) and their fixes (``tfmgr sanitize``).

Each problem has a TF7xx code and, when tfmgr can correct it, a fix that is either
*safe* (data values and world coordinates are preserved: ``--fix``) or *unsafe*
(``--fix-unsafe``: values are rescaled or rounded, or the image moves in space).

Needs nibabel and numpy (``tfmanager[content]``).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import nibabel as nb
import numpy as np

ATOL = 1e-3
#: Rotations (radians) beyond which an image is oblique
MAX_OBLIQUITY = 1e-2
#: Suffixes whose values are labels, and the type that stores them without scaling (TF715)
LABEL_DTYPES = {'dseg': np.dtype(np.int16), 'mask': np.dtype(np.uint8)}
LABELS = tuple(LABEL_DTYPES)
INT16 = np.iinfo(np.int16)
#: Anatomical images with fewer distinct values hold values truncated to whole numbers (TF714)
FEW_LEVELS = 128
#: ... and so do those with fewer, spread over a range of at least twice their number
#: (values truncated, then rescaled); 8-bit images have up to 256 values without gaps
SPARSE_LEVELS = 300
#: TF714 counts samples first: the central box leaves out this fraction at each end of an axis
SAMPLE_MARGIN = 0.2
#: ... and its voxels are drawn in rungs of a tenth, up to this many, before the whole image
SAMPLE_RUNGS = 4


@dataclass(frozen=True)
class Finding:
    code: str
    message: str
    fix: str | None = None
    """``'safe'``, ``'unsafe'``, or ``None`` when tfmgr cannot correct it."""
    action: str | None = None
    """How the fix corrects it, when a code has several (TF709: ``int16``, ``scaled``; TF715:
    the type to store, ``int16`` or ``uint8``, prefixed by ``round-`` when values are rounded)."""


@dataclass
class Fixed:
    """An image after its fixes, and what changed."""

    image: nb.Nifti1Image
    applied: list[Finding] = field(default_factory=list)
    moved: bool = False
    """Whether the grid (zooms, shape or origin) changed."""


def _defined_affine(img) -> bool:
    return bool(img.header.get_sform(coded=True)[1] or img.header.get_qform(coded=True)[1])


def _integer_valued(data) -> bool:
    if np.issubdtype(data.dtype, np.integer):
        return True
    return bool(np.all(np.isfinite(data)) and np.all(np.mod(data, 1) == 0))


def _stored(img):
    """The values as stored on disk, before any scaling (``scl_slope``, ``scl_inter``)."""
    proxy = img.dataobj
    return np.asanyarray(proxy.get_unscaled() if hasattr(proxy, 'get_unscaled') else proxy)


def _slope_inter(img) -> tuple[float, float]:
    """``scl_slope`` and ``scl_inter`` as nibabel applies them (1 and 0: unscaled).

    nibabel reads a ``scl_slope`` of 0 or NaN as no scaling, and moves both values from the
    header to the data proxy when it loads an image.
    """
    proxy = img.dataobj
    if hasattr(proxy, 'slope'):
        slope, inter = proxy.slope, proxy.inter
    else:
        slope, inter = img.header.get_slope_inter()
    return (1.0 if slope is None else float(slope)), (0.0 if inter is None else float(inter))


def _scaled(img) -> bool:
    """Whether the stored values are scaled (``scl_slope`` other than 1, or ``scl_inter``)."""
    return _slope_inter(img) != (1.0, 0.0)


def _label_storage(img, suffix, data, scaled) -> Finding | None:
    """TF715: segmentations stored as int16 and masks as uint8, without scaling."""
    dtype, target = img.get_data_dtype(), LABEL_DTYPES[suffix]
    if (dtype == target and not scaled) or not data.size:
        return None
    what = f'{"Segmentation" if suffix == "dseg" else "Mask"} stored as {dtype}'
    if scaled:
        slope, inter = _slope_inter(img)
        what += f' with scl_slope {slope:g} and scl_inter {inter:g}'
    if not np.all(np.isfinite(data)):
        return Finding('TF715', f'{what}, with non-finite values.')
    integer = _integer_valued(data)
    if not integer and not scaled:
        return Finding('TF715', f'{what}, with non-integer values.')
    values = data if integer else np.rint(data)
    low, high = float(values.min()), float(values.max())
    info = np.iinfo(target)
    if low < info.min or high > info.max:
        return Finding('TF715', f'{what}: values from {low:g} to {high:g} do not fit {target}.')
    if integer:
        return Finding('TF715', f'{what} (fix: {target}).', 'safe', target.name)
    off = float(np.max(np.abs(data - values)))
    return Finding(
        'TF715',
        f'{what}: values up to {off:.3g} off whole numbers (fix: round them, as {target}).',
        'unsafe',
        f'round-{target.name}',
    )


def _type_limits(stored) -> list:
    """The limits of an integer type that wrapped or cast values land on (TF713).

    The minimum of a signed type (a value below it wraps there; NaN cast to int16 is -32768)
    and the maximum of a type wider than 8 bits (255 is an ordinary value of 8-bit images).
    """
    if stored.dtype.kind not in 'iu':
        return []
    info = np.iinfo(stored.dtype)
    edges = [int(info.min)] if stored.dtype.kind == 'i' else []
    if stored.dtype.itemsize > 1:
        edges.append(int(info.max))
    return edges


def _levels(values):
    """The distinct finite values of an array, sorted."""
    distinct = np.unique(values)
    return distinct[np.isfinite(distinct)] if distinct.dtype.kind == 'f' else distinct


def _few_levels(stored):
    """The distinct finite values of ``stored``, or ``None`` if a sample has SPARSE_LEVELS.

    Counting every voxel sorts a copy of the image, so random samples of its central box
    (the middle 60% of each axis) go first: a tenth of the box's voxels, then a tenth more,
    up to SAMPLE_RUNGS tenths. A sample with SPARSE_LEVELS distinct values proves the image
    has as many, and TF714 cannot apply; otherwise every voxel is counted. The seed is fixed,
    so a file always gives the same findings.
    """
    box = stored[
        tuple(slice(int(n * SAMPLE_MARGIN), n - int(n * SAMPLE_MARGIN)) for n in stored.shape)
    ]
    rung = np.random.default_rng(0).integers(0, 10, size=box.shape, dtype=np.uint8)
    seen = _levels(box[rung == 0])
    for tenth in range(1, SAMPLE_RUNGS):
        if seen.size >= SPARSE_LEVELS:
            return None
        seen = np.union1d(seen, _levels(box[rung == tenth]))
    if seen.size >= SPARSE_LEVELS:
        return None
    return _levels(stored)


def payload_problem(path, img) -> str | None:
    """Why the voxel data of the NIfTI file at ``path`` cannot be read in full, if so.

    nibabel reads data lazily, so a valid header can hide a truncated or corrupt payload.
    The file is streamed (and decompressed) in chunks, without holding it in memory.
    """
    import gzip
    import zlib

    hdr = img.header
    # The proxy's offset: a loaded header resets vox_offset to 0
    offset = getattr(img.dataobj, 'offset', None) or int(hdr.get_data_offset())
    expected = int(offset) + int(np.prod(hdr.get_data_shape(), dtype=np.int64)) * int(
        hdr.get_data_dtype().itemsize
    )
    opener = gzip.open if str(path).endswith('.gz') else open
    size = 0
    try:
        with opener(path, 'rb') as stream:
            while chunk := stream.read(1 << 22):
                size += len(chunk)
    except (OSError, EOFError, zlib.error) as exc:
        return f'{type(exc).__name__}: {exc}'
    if size < expected:
        return f'Truncated: {size} bytes, the header needs {expected}.'
    return None


def inspect(img, suffix: str, anatomical: bool) -> list[Finding]:
    """The problems of an image (``anatomical``: a T1w, T2w... image of the template)."""
    found = []
    hdr = img.header
    sform, scode = hdr.get_sform(coded=True)
    qform, qcode = hdr.get_qform(coded=True)
    if scode == 0 and qcode == 0:
        found.append(Finding('TF702', 'Neither sform nor qform is set.'))
    elif scode and qcode and not np.allclose(sform, qform, atol=ATOL):
        found.append(Finding('TF702', 'sform and qform disagree (fix: qform := sform).', 'unsafe'))

    units = hdr.get_xyzt_units()[0]
    if units == 'unknown':
        found.append(Finding('TF710', 'Spatial units are not set (fix: mm).', 'safe'))
    elif units != 'mm':
        found.append(Finding('TF710', f'Spatial units are {units}, not mm.'))

    if _defined_affine(img):
        obliquity = float(np.max(nb.affines.obliquity(img.affine)))
        if obliquity > MAX_OBLIQUITY:
            found.append(
                Finding('TF708', f'Oblique by {obliquity:.3f} rad (fix: deoblique).', 'unsafe')
            )
        axes = ''.join(nb.aff2axcodes(img.affine))
        if axes != 'RAS':
            found.append(Finding('TF707', f'Axes {axes}, not RAS (fix: reorient).', 'safe'))

    scaled = _scaled(img)
    stored = _stored(img)
    if stored.size and np.min(stored) == np.max(stored):
        found.append(Finding('TF712', f'Every voxel stores {stored.flat[0]}.'))
    elif suffix not in LABELS and not scaled:
        edges = _type_limits(stored)
        at_edges = int(np.isin(stored, edges).sum()) if edges else 0
        if at_edges:
            found.append(
                Finding(
                    'TF713',
                    f'{at_edges} voxels at the limits of {stored.dtype} '
                    f'({" or ".join(map(str, edges))}): wrapped or cast values.',
                )
            )
    values = _few_levels(stored) if anatomical and stored.size else None
    if values is not None:
        span = float(values[-1]) - float(values[0]) if values.size else 0.0
        if 1 < values.size < FEW_LEVELS or (
            1 < values.size < SPARSE_LEVELS and span >= 2 * values.size
        ):
            found.append(
                Finding(
                    'TF714',
                    f'{values.size} distinct values, from {values[0]:g} to {values[-1]:g}: '
                    'values truncated to whole numbers.',
                )
            )

    dtype = img.get_data_dtype()
    data = None
    if suffix in LABELS or anatomical or suffix == 'probseg':
        # One payload in memory at a time: unscaled, the stored values are the data
        if scaled:
            del stored
            data = np.asanyarray(img.dataobj)
        else:
            data = stored
    if suffix in LABELS:
        finding = _label_storage(img, suffix, data, scaled)
        if finding is not None:
            found.append(finding)
    elif anatomical:
        integer = _integer_valued(data)
        if np.issubdtype(dtype, np.integer):
            if (
                dtype.itemsize > 2
                and integer
                and data.size
                and INT16.min <= data.min()
                and data.max() <= INT16.max
            ):
                found.append(
                    Finding('TF709', f'Values stored as {dtype} fit in int16.', 'safe', 'int16')
                )
        elif np.issubdtype(dtype, np.floating):
            if not np.all(np.isfinite(data)):
                found.append(Finding('TF709', f'Stored as {dtype}, with non-finite values.'))
            elif integer and data.size and INT16.min <= data.min() and data.max() <= INT16.max:
                found.append(
                    Finding(
                        'TF709', f'Integer values stored as {dtype} (fix: int16).', 'safe', 'int16'
                    )
                )
            else:
                found.append(
                    Finding(
                        'TF709',
                        f'Stored as {dtype} (fix: int16 with slope and intercept, '
                        'which rounds values).',
                        'unsafe',
                        'scaled',
                    )
                )

    if suffix == 'probseg':
        low, high = float(np.nanmin(data)), float(np.nanmax(data))
        if low < -ATOL or high > 1 + ATOL:
            found.append(
                Finding(
                    'TF703',
                    f'Values in [{low:g}, {high:g}] (fix: clip below 0, divide by the maximum).',
                    'unsafe' if high > 0 else None,
                )
            )
    return found


def _deoblique(affine, shape):
    """The closest cardinal affine, keeping voxel sizes and the world center of the image."""
    rotation = affine[:3, :3]
    zooms = np.sqrt((rotation**2).sum(axis=0))
    ornt = nb.orientations.io_orientation(affine)
    cardinal = np.zeros((3, 3))
    for axis, (world, flip) in enumerate(ornt):
        cardinal[int(world), axis] = flip * zooms[axis]
    center = (np.asarray(shape[:3], dtype=float) - 1) / 2
    world_center = affine[:3, :3] @ center + affine[:3, 3]
    new = np.eye(4)
    new[:3, :3] = cardinal
    new[:3, 3] = world_center - cardinal @ center
    return new


def apply(img, findings: list[Finding], unsafe: bool = False) -> Fixed:
    """Apply the fixes of ``findings`` (safe ones, and unsafe ones if ``unsafe``)."""
    todo = [f for f in findings if f.fix == 'safe' or (unsafe and f.fix == 'unsafe')]
    codes = {f.code for f in todo}
    if not todo:
        return Fixed(img)

    hdr = img.header.copy()
    sform, scode = hdr.get_sform(coded=True)
    qform, qcode = hdr.get_qform(coded=True)
    affine = img.affine.copy()
    data = np.asanyarray(img.dataobj)
    before = (tuple(np.round(img.header.get_zooms()[:3], 6)), img.shape[:3], affine[:3, 3])

    if 'TF710' in codes:
        hdr.set_xyzt_units(xyz='mm', t=hdr.get_xyzt_units()[1])
    if 'TF708' in codes:
        affine = _deoblique(affine, data.shape)
    if 'TF707' in codes:
        ornt = nb.orientations.io_orientation(affine)
        transform = nb.orientations.ornt_transform(ornt, nb.orientations.axcodes2ornt('RAS'))
        data = nb.orientations.apply_orientation(data, transform)
        affine = affine @ nb.orientations.inv_ornt_aff(transform, img.shape)

    target = hdr.get_data_dtype()
    for finding in todo:
        if finding.code == 'TF703':
            data = np.clip(np.asarray(data, dtype=np.float32), 0, None)
            high = float(data.max())
            if high > 1:
                data = data / high
            target = np.dtype(np.float32)
        elif finding.code == 'TF709':
            if finding.action == 'scaled':
                target = np.dtype(np.int16)  # nibabel computes slope and intercept
            elif finding.action == 'int16':
                data = np.asarray(data).astype(np.int16)
                target = np.dtype(np.int16)
        elif finding.code == 'TF715':
            target = np.dtype(finding.action.removeprefix('round-'))
            values = np.asarray(data)
            if finding.action.startswith('round-'):
                values = np.rint(values)
            data = values.astype(target)

    hdr.set_data_dtype(target)
    hdr.set_slope_inter(np.nan, np.nan)
    new = nb.Nifti1Image(data, affine, hdr)
    # Both forms get the (fixed) affine: qform := sform when they disagreed (TF702)
    new.header.set_sform(affine, int(scode))
    new.header.set_qform(affine, int(qcode))
    after = (tuple(np.round(new.header.get_zooms()[:3], 6)), new.shape[:3], affine[:3, 3])
    moved = before[0] != after[0] or before[1] != after[1] or not np.allclose(before[2], after[2])
    return Fixed(new, applied=todo, moved=moved)


def grid(img) -> dict:
    """The grid of an image, as a ``res`` block describes it."""
    return {
        'zooms': [round(float(z), 6) for z in img.header.get_zooms()[:3]],
        'shape': [int(n) for n in img.shape[:3]],
        'origin': [round(float(o), 6) for o in img.affine[:3, 3]],
    }
