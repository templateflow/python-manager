"""TF7xx on synthetic images."""

from __future__ import annotations

import json

import pytest

from tfmanager.tests.conftest import LABEL, template_files
from tfmanager.tree import DirectoryTree
from tfmanager.validate import validate_template

nb = pytest.importorskip('nibabel')
np = pytest.importorskip('numpy')

T = f'tpl-{LABEL}'


def _write(root, files):
    for path, content in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if content is None:
            continue
        target.write_text(content) if isinstance(content, str) else target.write_bytes(content)


def _image(path, data, zooms=(1.0, 1.0, 1.0), origin=(-5.0, -6.0, -5.0)):
    affine = np.diag([*zooms, 1.0])
    affine[:3, 3] = origin
    img = nb.Nifti1Image(np.asarray(data), affine)
    img.header.set_sform(affine, 4)
    img.header.set_qform(affine, 4)
    img.header.set_xyzt_units('mm')
    img.to_filename(path)


def _ramp(shape, dtype):
    return np.arange(np.prod(shape), dtype=dtype).reshape(shape)


@pytest.fixture
def template(tmp_path):
    root = tmp_path / T
    files = {k: v for k, v in template_files().items() if v is not None}
    _write(root, files)
    seg = np.zeros((10, 12, 10), dtype='int16')
    seg[2:4, 2:4, 2:4] = 1
    seg[5:7, 5:7, 5:7] = 2
    _image(root / f'{T}_res-1_T1w.nii.gz', _ramp((10, 12, 10), 'int16'))
    _image(root / f'{T}_res-2_T1w.nii.gz', _ramp((5, 6, 5), 'int16'), zooms=(2.0, 2.0, 2.0))
    _image(root / f'{T}_atlas-Smith2020_res-1_dseg.nii.gz', seg)
    _image(root / f'{T}_res-1_label-GM_probseg.nii.gz', _ramp((10, 12, 10), 'float32') / 1200)
    return root


def content_codes(root):
    issues = validate_template(DirectoryTree(root), mode='strict', level='content')
    return {i.code for i in issues if i.severity != 'info'}


def test_valid(template):
    assert content_codes(template) == set()


def test_grid_mismatch(template):
    _image(template / f'{T}_res-1_T1w.nii.gz', np.ones((10, 12, 11), dtype='float32'))
    assert 'TF701' in content_codes(template)


def test_probseg_range(template):
    _image(
        template / f'{T}_res-1_label-GM_probseg.nii.gz',
        np.full((10, 12, 10), 2.0, dtype='float32'),
    )
    assert 'TF703' in content_codes(template)


def test_dseg_values(template):
    _image(
        template / f'{T}_atlas-Smith2020_res-1_dseg.nii.gz',
        np.full((10, 12, 10), 0.5, dtype='float32'),
    )
    assert 'TF704' in content_codes(template)


def test_dseg_labels(template):
    seg = np.zeros((10, 12, 10), dtype='int16')
    seg[0, 0, 0] = 7
    _image(template / f'{T}_atlas-Smith2020_res-1_dseg.nii.gz', seg)
    assert 'TF705' in content_codes(template)


def test_label_storage(template):
    path = template / f'{T}_atlas-Smith2020_res-1_dseg.nii.gz'
    _image(path, np.asanyarray(nb.load(path).dataobj).astype('uint8'))
    assert content_codes(template) == {'TF715'}


def test_probseg_volumes(template):
    _image(
        template / f'{T}_res-1_desc-tissue_probseg.nii.gz',
        np.full((10, 12, 10, 3), 0.3, dtype='float32'),
    )
    (template / f'{T}_desc-tissue_probseg.tsv').write_text('index\tname\n0\tCSF\n1\tGM\n')
    assert 'TF706' in content_codes(template)


def test_cohort_override(template):
    desc = json.loads((template / 'template_description.json').read_text())
    desc['cohort'] = {
        '1': {'age': [1, 2], 'units': 'years', 'res': {'1': {'shape': [10, 12, 11]}}}
    }
    (template / 'template_description.json').write_text(json.dumps(desc))
    (template / 'cohort-1').mkdir()
    _image(
        template / 'cohort-1' / f'{T}_cohort-1_res-1_T1w.nii.gz',
        np.ones((10, 12, 11), dtype='float32'),
    )
    issues = validate_template(DirectoryTree(template), mode='strict', level='content')
    assert 'TF701' not in {i.code for i in issues}


def test_unreadable_image(template):
    (template / f'{T}_res-1_T1w.nii.gz').write_bytes(b'not an image')
    assert content_codes(template) == {'TF711'}


def _truncate(path):
    """Keep the header and half of the voxel data (a valid gzip stream)."""
    import gzip

    raw = gzip.decompress(path.read_bytes())
    path.write_bytes(gzip.compress(raw[: 352 + (len(raw) - 352) // 2]))


def test_truncated_payloads(template):
    """nibabel reads lazily: images whose data are never read are streamed in full."""
    boldref = template / f'{T}_res-1_boldref.nii.gz'
    _image(boldref, np.ones((10, 12, 10), dtype='int16'))
    assert 'TF711' not in content_codes(template)
    _truncate(boldref)
    issues = validate_template(DirectoryTree(template), mode='strict', level='content')
    assert [i.message for i in issues if i.code == 'TF711'] == [
        'Truncated: 1552 bytes, the header needs 2752.'
    ]
    # A broken gzip stream
    boldref.write_bytes(boldref.read_bytes()[:-12])
    assert 'TF711' in content_codes(template)


def _gifti(path, data, intent='NIFTI_INTENT_LABEL'):
    darray = nb.gifti.GiftiDataArray(np.asarray(data), intent=intent)
    nb.save(nb.gifti.GiftiImage(darrays=[darray]), path)


@pytest.mark.parametrize(
    ('data', 'intent', 'flagged'),
    [
        (np.array([0, 1, 1, 0], dtype='int32'), 'NIFTI_INTENT_LABEL', False),
        (np.array([0, 1, 1, 0], dtype='uint8'), 'NIFTI_INTENT_LABEL', True),  # onavg, SUIT
        (np.array([-0.0, 1, 1, 0], dtype='float32'), 'NIFTI_INTENT_NONE', True),  # fsLR
    ],
)
def test_label_gifti_type(template, data, intent, flagged):
    """TF716: label files store NIFTI_INTENT_LABEL arrays as NIFTI_TYPE_INT32."""
    _gifti(template / f'{T}_hemi-L_den-10k_desc-cortex_mask.label.gii', data, intent)
    assert content_codes(template) == ({'TF716'} if flagged else set())


def test_label_gifti_unreadable(template):
    (template / f'{T}_hemi-L_den-10k_desc-cortex_mask.label.gii').write_text('<GIFTI><Data')
    issues = validate_template(DirectoryTree(template), mode='strict', level='content')
    assert [i.message[:15] for i in issues if i.code == 'TF716'] == ['Unreadable XML:']
