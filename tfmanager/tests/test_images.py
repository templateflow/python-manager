"""TF702-TF715 on synthetic images, and their fixes."""

from __future__ import annotations

import pytest

nb = pytest.importorskip('nibabel')
np = pytest.importorskip('numpy')

from tfmanager import images  # noqa: E402

INT16 = np.iinfo(np.int16)

SHAPE = (6, 7, 8)


def _img(data, affine=None, units='mm'):
    affine = np.diag([1.0, 1.0, 1.0, 1.0]) if affine is None else affine
    img = nb.Nifti1Image(np.asarray(data), affine)
    img.header.set_sform(affine, 4)
    img.header.set_qform(affine, 4)
    if units:
        img.header.set_xyzt_units(units)
    return nb.Nifti1Image.from_bytes(img.to_bytes())


def _codes(img, suffix='T1w', anatomical=True):
    return {f.code: f for f in images.inspect(img, suffix, anatomical)}


def _world(img, ijk):
    return nb.affines.apply_affine(img.affine, ijk)


def _ramp(dtype='int16'):
    return np.arange(np.prod(SHAPE), dtype=dtype).reshape(SHAPE)


def test_clean_image():
    assert _codes(_img(_ramp())) == {}


def test_constant_image():
    finding = _codes(_img(np.zeros(SHAPE, dtype='int16')))['TF712']
    assert finding.message == 'Every voxel stores 0.'
    assert finding.fix is None
    assert 'TF712' in _codes(_img(np.full(SHAPE, 0.5, dtype='float32')), 'probseg', False)
    # SPM-style data (uint8 scaled to 0 to 0.87) cast to uint8 without its slope: all zero
    spm = (np.arange(np.prod(SHAPE)).reshape(SHAPE) % 224) * 0.0039
    assert 'TF712' in _codes(_img(spm.astype('uint8')))
    # A scaled image is judged by its stored values
    scaled = _img(_ramp())
    scaled.header.set_slope_inter(0.003, 0.0)
    assert 'TF712' not in _codes(nb.Nifti1Image.from_bytes(scaled.to_bytes()))


def test_reorient_is_safe_and_keeps_world_coordinates():
    lps = np.diag([-1.0, -1.0, 1.0, 1.0])
    lps[:3, 3] = [10, 20, -5]
    data = np.arange(np.prod(SHAPE), dtype='int16').reshape(SHAPE)
    img = _img(data, lps)
    finding = _codes(img)['TF707']
    assert finding.fix == 'safe'
    assert 'LPS' in finding.message

    fixed = images.apply(img, [finding])
    assert ''.join(nb.aff2axcodes(fixed.image.affine)) == 'RAS'
    assert fixed.moved  # the origin is now another corner
    # The voxel holding a value is at the same place in the world
    out = np.asanyarray(fixed.image.dataobj)
    value = data[1, 2, 3]
    where = np.argwhere(out == value)[0]
    assert np.allclose(_world(fixed.image, where), _world(img, (1, 2, 3)))


def test_oblique_is_unsafe():
    angle = 0.1
    rotation = np.eye(4)
    rotation[:2, :2] = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
    img = _img(np.ones(SHAPE, dtype='int16'), rotation)
    finding = _codes(img)['TF708']
    assert finding.fix == 'unsafe'
    assert images.apply(img, [finding]).applied == []  # not without unsafe=True

    fixed = images.apply(img, [finding], unsafe=True)
    assert np.max(nb.affines.obliquity(fixed.image.affine)) < 1e-6
    center = (np.asarray(SHAPE) - 1) / 2
    assert np.allclose(_world(fixed.image, center), _world(img, center))


def _reloaded(fixed):
    return nb.Nifti1Image.from_bytes(fixed.image.to_bytes())


def _raw_scaling(img, slope, inter=0.0):
    """The image with these bytes in scl_slope and scl_inter (nibabel refuses a slope of 0)."""
    raw = bytearray(img.to_bytes())
    raw[112:120] = np.array([slope, inter], dtype=img.header.endianness + 'f4').tobytes()
    return nb.Nifti1Image.from_bytes(bytes(raw))


def test_label_storage():
    """TF715: masks as uint8 and segmentations as int16, without scaling."""
    mask = np.zeros(SHAPE, dtype='float64')
    mask[1:3, 1:3, 1:3] = 1
    finding = _codes(_img(mask), 'mask', False)['TF715']
    assert finding.message == 'Mask stored as float64 (fix: uint8).'
    assert (finding.fix, finding.action) == ('safe', 'uint8')
    fixed = images.apply(_img(mask), [finding])
    assert fixed.image.get_data_dtype() == np.uint8
    assert np.array_equal(np.asanyarray(fixed.image.dataobj), mask)
    assert not fixed.moved

    # Segmentations are int16, also when uint8 holds their labels
    labels = (_ramp() % 7).astype('uint8')
    finding = _codes(_img(labels), 'dseg', False)['TF715']
    assert finding.message == 'Segmentation stored as uint8 (fix: int16).'
    assert (finding.fix, finding.action) == ('safe', 'int16')
    out = _reloaded(images.apply(_img(labels), [finding]))
    assert out.get_data_dtype() == np.int16
    assert np.array_equal(np.asanyarray(out.dataobj), labels)
    assert not images._scaled(out)
    assert 'TF709' not in _codes(_img(labels), 'dseg', False)  # TF709 is for anatomical images

    # As the rule says, with scl_slope 0 or NaN (nibabel's default) or 1 and scl_inter 0
    assert _codes(_img(labels.astype('int16')), 'dseg', False) == {}
    assert _codes(_img(mask.astype('uint8')), 'mask', False) == {}
    for slope in (0.0, np.nan, 1.0):
        same = _raw_scaling(_img(labels.astype('int16')), slope)
        assert _codes(same, 'dseg', False) == {}
    assert 'TF715' in _codes(_raw_scaling(_img(labels.astype('int16')), 1.0, 2.0), 'dseg', False)

    # Values that int16 or uint8 does not hold are reported, without a fix
    many = _ramp('int32') * 1000
    finding = _codes(_img(many), 'dseg', False)['TF715']
    assert finding.message == (
        'Segmentation stored as int32: values from 0 to 335000 do not fit int16.'
    )
    assert finding.fix is None
    assert _codes(_img(mask * 300), 'mask', False)['TF715'].fix is None
    assert _codes(_img(mask - 1), 'mask', False)['TF715'].fix is None
    halves = _codes(_img(mask / 2), 'mask', False)['TF715']
    assert halves.message == 'Mask stored as float64, with non-integer values.'
    assert halves.fix is None


def test_scaled_labels_round_only_unsafe():
    """TF715: scaled labels (NKI's, uint8 with scl_slope 207/255) are rounded with --fix-unsafe."""
    img = _scaled((_ramp() % 8).astype('uint8'), 207 / 255)
    read = np.asanyarray(img.dataobj)
    assert not np.array_equal(read, np.rint(read))  # 0.81, 1.62, ...
    finding = _codes(img, 'dseg', False)['TF715']
    assert finding.message.startswith(
        'Segmentation stored as uint8 with scl_slope 0.811765 and scl_inter 0: values up to 0.'
    )
    assert finding.message.endswith(' off whole numbers (fix: round them, as int16).')
    assert (finding.fix, finding.action) == ('unsafe', 'round-int16')
    assert images.apply(img, [finding]).applied == []  # not with --fix alone
    out = _reloaded(images.apply(img, [finding], unsafe=True))
    assert out.get_data_dtype() == np.int16
    assert not images._scaled(out)
    assert np.array_equal(np.asanyarray(out.dataobj), np.rint(read))

    # Scaled values that are whole numbers are stored as they read: a safe fix
    doubled = _scaled((_ramp() % 8).astype('uint8'), 2.0)
    finding = _codes(doubled, 'mask', False)['TF715']
    assert (finding.fix, finding.action) == ('safe', 'uint8')
    out = _reloaded(images.apply(doubled, [finding]))
    assert np.array_equal(np.asanyarray(out.dataobj), (_ramp() % 8) * 2)


def test_float_anatomical_to_int16():
    integers = np.arange(np.prod(SHAPE), dtype='float32').reshape(SHAPE)
    finding = _codes(_img(integers))['TF709']
    assert (finding.fix, finding.action) == ('safe', 'int16')
    fixed = images.apply(_img(integers), [finding])
    assert fixed.image.get_data_dtype() == np.int16
    assert np.array_equal(np.asanyarray(fixed.image.dataobj), integers)

    rng = np.random.default_rng(0)
    floats = rng.normal(500, 100, SHAPE).astype('float32')
    finding = _codes(_img(floats))['TF709']
    assert (finding.fix, finding.action) == ('unsafe', 'scaled')
    fixed = images.apply(_img(floats), [finding], unsafe=True)
    stored = nb.Nifti1Image.from_bytes(fixed.image.to_bytes())
    assert stored.get_data_dtype() == np.int16
    slope = float(stored.dataobj.slope)  # nibabel moves scl_slope to the data proxy
    assert slope not in (0, 1)
    assert np.max(np.abs(stored.get_fdata() - floats)) <= slope / 2 + 1e-6

    wide = np.arange(np.prod(SHAPE), dtype='int32').reshape(SHAPE)
    finding = _codes(_img(wide))['TF709']
    assert (finding.fix, finding.action) == ('safe', 'int16')
    fixed = images.apply(_img(wide), [finding])
    assert fixed.image.get_data_dtype() == np.int16
    assert np.array_equal(np.asanyarray(fixed.image.dataobj), wide)
    assert 'TF709' not in _codes(_img(wide * 1000))  # beyond int16: int32 is needed

    with_nan = floats.copy()
    with_nan[0, 0, 0] = np.nan
    assert _codes(_img(with_nan))['TF709'].fix is None


def _scaled(data, slope):
    img = _img(data)
    img.header.set_slope_inter(slope, 0.0)
    return nb.Nifti1Image.from_bytes(img.to_bytes())


def test_type_limits():
    # NaN cast to int16 (VALiDATe29) and wrapped values (RESILIENT)
    nan_cast = _ramp() % 3
    nan_cast[:2] = INT16.min
    finding = _codes(_img(nan_cast), 'FA')['TF713']
    assert finding.message.startswith(f'{2 * 7 * 8} voxels at the limits of int16 (-32768 or ')
    assert finding.fix is None
    wrapped = _ramp() * 100
    wrapped[0, 0, :2] = INT16.max
    assert 'TF713' in _codes(_img(wrapped), 'MD', False)  # not only anatomical suffixes
    # Scaled images may store their maximum at 32767 (int16 with a slope)
    top = _ramp() * 97
    assert 'TF713' not in _codes(_scaled(top, 0.003))
    # 255 is an ordinary value of 8-bit images; labels may use any value
    assert 'TF713' not in _codes(_img((_ramp() % 256).astype('uint8')))
    full = _ramp('uint16')
    full[0, 0, 0] = np.iinfo(np.uint16).max
    assert 'TF713' in _codes(_img(full))
    assert 'TF713' not in _codes(_img(nan_cast), 'dseg', False)


def test_few_levels():
    # Truncated to whole numbers (MNI152NLin2009cSym, MNIPediatricAsym): about 100 values
    finding = _codes(_img(_ramp() % 99))['TF714']
    assert finding.message.startswith('99 distinct values, from 0 to 98')
    assert finding.fix is None
    # Truncated, then rescaled (MNI305 in 2022): 111 values spread from 0 to 11,880
    assert 'TF714' in _codes(_img((_ramp() % 111) * 108))
    # 8-bit images (FSL, FreeSurfer) have up to 256 values without gaps
    assert 'TF714' not in _codes(_img(_ramp() % 256))
    assert 'TF714' not in _codes(_img((_ramp() % 203).astype('uint8')))
    # Many values, scaled or not; and only anatomical images
    assert 'TF714' not in _codes(_scaled(_ramp() * 97, 0.003))
    assert 'TF714' not in _codes(_img(_ramp() % 99), 'dseg', False)
    floats = (_ramp('float32') % 99) / 7
    assert 'TF714' in _codes(_img(floats))  # few values, also as floats
    # The span of int16 values is computed without overflow (-32768 to 1: VALiDATe29's FA)
    fa = _ramp() % 200
    fa[0] = INT16.min
    assert 'TF714' in _codes(_img(fa), 'FA')


def test_few_levels_samples_first(monkeypatch):
    """TF714 counts samples of the central box first, and every voxel only if they fall short."""
    counted = []
    levels = images._levels

    def recorded(values):
        counted.append(np.size(values))
        return levels(values)

    monkeypatch.setattr(images, '_levels', recorded)
    shape = (40, 40, 40)
    many = (np.arange(np.prod(shape)) % 30000).astype('int16').reshape(shape)
    # A tenth of the central box (24 voxels a side) has enough values: one rung, no full count
    assert images._few_levels(many) is None
    assert len(counted) == 1 and counted[0] < 24**3 // 8
    # Few values in the box, many around it: four rungs, then every voxel, so nothing is missed
    ring = many.copy()
    ring[8:32, 8:32, 8:32] %= 5
    counted.clear()
    assert images._few_levels(ring).size >= images.SPARSE_LEVELS
    assert len(counted) == images.SAMPLE_RUNGS + 1 and counted[-1] == ring.size
    # The seed is fixed: the same voxels every time
    first, counted[:] = list(counted), []
    images._few_levels(ring)
    assert counted == first
    assert 'TF714' not in _codes(_img(ring))


def test_payload_read_once(monkeypatch):
    """inspect holds one copy of the voxel data: large 4D probsegs take gigabytes."""
    from nibabel.arrayproxy import ArrayProxy

    reads = []
    read = ArrayProxy._get_unscaled

    def counted(self, *args, **kwargs):
        reads.append(1)
        return read(self, *args, **kwargs)

    monkeypatch.setattr(ArrayProxy, '_get_unscaled', counted)
    # Unscaled: the stored values are the data, read once for TF703 and TF712 to TF714
    probseg = _ramp('float32') / np.prod(SHAPE)
    assert 'TF703' in _codes(_img(probseg * 2), 'probseg', False)
    assert len(reads) == 1
    assert _codes(_img(_ramp())) == {}
    assert len(reads) == 2
    # Scaled: the stored values are released before the scaled values are read
    scaled = _scaled(_ramp() * 97, 0.003)  # its helper reads the image it rewrites
    reads.clear()
    assert 'TF709' not in _codes(scaled)
    assert len(reads) == 2


def test_units():
    finding = _codes(_img(np.ones(SHAPE, dtype='int16'), units=None))['TF710']
    assert finding.fix == 'safe'
    fixed = images.apply(_img(np.ones(SHAPE, dtype='int16'), units=None), [finding])
    assert fixed.image.header.get_xyzt_units()[0] == 'mm'
    assert _codes(_img(np.ones(SHAPE, dtype='int16'), units='micron'))['TF710'].fix is None


def test_forms():
    unset = _img(np.ones(SHAPE, dtype='int16'))
    unset.header.set_sform(unset.affine, 0)
    unset.header.set_qform(unset.affine, 0)
    assert _codes(unset)['TF702'].fix is None
    img = _img(np.ones(SHAPE, dtype='int16'))
    shifted = img.affine.copy()
    shifted[0, 3] = 3
    img.header.set_qform(shifted, 4)
    img = nb.Nifti1Image.from_bytes(img.to_bytes())
    finding = _codes(img)['TF702']
    assert finding.fix == 'unsafe'
    fixed = images.apply(img, [finding], unsafe=True)
    sform, qform = fixed.image.header.get_sform(), fixed.image.header.get_qform()
    assert np.allclose(sform, qform)
    assert np.allclose(qform, img.header.get_sform())


def test_probseg_range():
    data = np.zeros(SHAPE, dtype='float32')
    data[1, 1, 1] = 255
    data[2, 2, 2] = -1
    finding = _codes(_img(data), 'probseg', False)['TF703']
    assert finding.fix == 'unsafe'
    fixed = images.apply(_img(data), [finding], unsafe=True)
    out = np.asanyarray(fixed.image.dataobj)
    assert out.min() == 0 and out.max() == 1
    assert out[1, 1, 1] == 1
