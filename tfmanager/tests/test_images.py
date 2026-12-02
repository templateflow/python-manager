"""TF702-TF710 on synthetic images, and their fixes."""

from __future__ import annotations

import pytest

nb = pytest.importorskip('nibabel')
np = pytest.importorskip('numpy')

from tfmanager import images  # noqa: E402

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


def test_clean_image():
    assert _codes(_img(np.ones(SHAPE, dtype='int16'))) == {}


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


def test_labels_narrow_safely():
    mask = np.zeros(SHAPE, dtype='float64')
    mask[1:3, 1:3, 1:3] = 1
    img = _img(mask)
    finding = _codes(img, 'mask', False)['TF709']
    assert finding.fix == 'safe'
    fixed = images.apply(img, [finding])
    assert fixed.image.get_data_dtype() == np.uint8
    assert np.array_equal(np.asanyarray(fixed.image.dataobj), mask)
    assert not fixed.moved

    many = np.arange(np.prod(SHAPE), dtype='int32').reshape(SHAPE)
    assert 'uint16' in _codes(_img(many), 'dseg', False)['TF709'].message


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
