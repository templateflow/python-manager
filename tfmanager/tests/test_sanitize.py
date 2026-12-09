"""``tfmgr sanitize``: lint the images, fix them, keep the res blocks in step."""

from __future__ import annotations

import json
import os

import pytest
from click.testing import CliRunner

from tfmanager.cli import cli
from tfmanager.tests import test_content
from tfmanager.tests.test_content import T, _image

#: The strict-valid template, with images
template = test_content.template
nb = pytest.importorskip('nibabel')
np = pytest.importorskip('numpy')


def _lps_t1w(root, name=f'{T}_res-1_T1w.nii.gz'):
    """The res-1 T1w in LPS order, on the grid template_description.json describes."""
    affine = np.diag([-1.0, -1.0, 1.0, 1.0])
    affine[:3, 3] = [-5.0, -6.0, -5.0]  # the described origin
    data = np.arange(10 * 12 * 10, dtype='int16').reshape((10, 12, 10))
    img = nb.Nifti1Image(data, affine)
    img.header.set_sform(affine, 4)
    img.header.set_qform(affine, 4)
    img.header.set_xyzt_units('mm')
    img.to_filename(root / name)
    return img


def _run(*args):
    return CliRunner().invoke(cli, ['sanitize', *map(str, args)])


def test_check_lists_and_changes_nothing(template):
    assert _run(template).exit_code == 0
    _lps_t1w(template)
    before = (template / f'{T}_res-1_T1w.nii.gz').read_bytes()
    result = _run(template, '--check')
    assert result.exit_code == 1
    assert 'TF707 not-ras' in result.output
    assert '[fix]' in result.output
    assert '1 problem: 1 fixable with --fix.' in result.output
    assert (template / f'{T}_res-1_T1w.nii.gz').read_bytes() == before


def test_fix_reorients_and_updates_the_res_block(template):
    """Reorienting moves the origin: the res-1 block follows, so TF701 does not appear."""
    # Every res-1 image in LPS, so that the block can follow them all
    for name in (f'{T}_res-1_T1w.nii.gz',):
        _lps_t1w(template, name)
    for name in (f'{T}_atlas-Smith2020_res-1_dseg.nii.gz', f'{T}_res-1_label-GM_probseg.nii.gz'):
        img = nb.load(template / name)
        data = np.asanyarray(img.dataobj)[::-1, ::-1, :]
        _lps = np.diag([-1.0, -1.0, 1.0, 1.0])
        _lps[:3, 3] = [-5.0, -6.0, -5.0]
        out = nb.Nifti1Image(data, _lps)
        out.header.set_sform(_lps, 4)
        out.header.set_qform(_lps, 4)
        out.header.set_xyzt_units('mm')
        out.to_filename(template / name)

    result = _run(template, '--fix', '--format', 'json')
    report = json.loads(result.output)
    assert result.exit_code == 0, result.output
    assert set(report['fixed']) == {
        f'{T}_res-1_T1w.nii.gz',
        f'{T}_atlas-Smith2020_res-1_dseg.nii.gz',
        f'{T}_res-1_label-GM_probseg.nii.gz',
    }
    assert report['issues'] == []
    desc = json.loads((template / 'template_description.json').read_text())
    # The new origin is the world position of the old voxel (9, 11, 0)
    assert desc['res']['1']['origin'] == [-14.0, -17.0, -5.0]
    assert desc['res']['2']['origin'] == [-5.0, -6.0, -5.0]
    fixed = nb.load(template / f'{T}_res-1_T1w.nii.gz')
    assert ''.join(nb.aff2axcodes(fixed.affine)) == 'RAS'


def test_fix_stores_segmentations_as_int16(template):
    path = template / f'{T}_atlas-Smith2020_res-1_dseg.nii.gz'
    labels = np.asanyarray(nb.load(path).dataobj)
    _image(path, labels.astype('uint8'))
    result = _run(template, '--fix', '--format', 'json')
    assert result.exit_code == 0, result.output
    assert set(json.loads(result.output)['fixed']) == {path.name}
    fixed = nb.load(path)
    assert fixed.get_data_dtype() == np.int16
    assert np.array_equal(np.asanyarray(fixed.dataobj), labels)


def test_res_block_kept_when_images_disagree(template):
    """Only the T1w moves: the res-1 block still describes the other res-1 images."""
    _lps_t1w(template)
    result = _run(template, '--fix', '--format', 'json')
    report = json.loads(result.output)
    assert report['updated'] == []
    assert [i['code'] for i in report['issues']] == ['TF701']
    assert result.exit_code == 1


def test_unsafe_fixes_need_the_flag(template):
    data = np.zeros((10, 12, 10), dtype='float32')
    data[2, 2, 2] = 100
    _image(template / f'{T}_res-1_label-GM_probseg.nii.gz', data)
    result = _run(template, '--fix')
    assert result.exit_code == 1
    assert 'TF703 probseg-range' in result.output
    assert '[fix-unsafe]' in result.output
    assert '0 fixable with --fix, 1 more with --fix-unsafe' in result.output

    result = _run(template, '--fix-unsafe')
    assert result.exit_code == 0, result.output
    assert f'Fixed {T}_res-1_label-GM_probseg.nii.gz: TF703' in result.output
    fixed = np.asanyarray(nb.load(template / f'{T}_res-1_label-GM_probseg.nii.gz').dataobj)
    assert fixed.max() == 1


def test_annexed_images_become_regular_files(template):
    """The annex object is never written: the link is replaced by the fixed image."""
    name = f'{T}_res-1_T1w.nii.gz'
    key = 'MD5E-s1--0123456789abcdef0123456789abcdef.nii.gz'
    objects = template / '.git' / 'annex' / 'objects' / 'Xx' / 'Yy' / key
    objects.mkdir(parents=True)
    _lps_t1w(objects, key)
    (template / name).unlink()
    os.symlink(os.path.relpath(objects / key, template), template / name)
    original = (objects / key).read_bytes()

    _run(template, '--fix')
    assert not (template / name).is_symlink()
    assert ''.join(nb.aff2axcodes(nb.load(template / name).affine)) == 'RAS'
    assert (objects / key).read_bytes() == original


def test_without_nibabel_sanitize_fails(template, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, 'nibabel', None)
    result = _run(template, '--check')
    assert result.exit_code == 2
    assert 'needs tfmanager[content]' in result.output
