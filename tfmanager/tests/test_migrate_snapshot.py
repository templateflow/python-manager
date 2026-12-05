"""Snapshots of templates (zip and checkout) and the facts of image headers."""

from __future__ import annotations

import hashlib
import json
import os
import zipfile
from collections import Counter
from pathlib import Path

import pytest
from click.testing import CliRunner

from tfmanager.cli import cli
from tfmanager.migrate.headers import Header, HeaderIndex, dump, load, needed, read_header
from tfmanager.migrate.snapshot import (
    Entry,
    Snapshot,
    load_checkout,
    load_v2_zip,
    read_rows,
)

T = 'tpl-Test'
DESCRIPTION = json.dumps({'Identifier': 'Test', 'res': {'1': {'zooms': [1, 1, 1]}}}) + '\n'
TEXT = {
    'template_description.json': DESCRIPTION,
    'tpl-Test_atlas-A_dseg.tsv': 'index\tname\n1\tA\n',
}


def _key(data: bytes, ext: str = '.nii.gz') -> str:
    return f'MD5E-s{len(data)}--{hashlib.md5(data).hexdigest()}{ext}'


def _extension(path: str) -> str:
    return '.nii.gz' if path.endswith('.nii.gz') else Path(path).suffix


def _annex(root: Path, path: str, data: bytes, present: bool = False) -> str:
    """An annexed file: a symbolic link to its key (and the content, if ``present``)."""
    key = _key(data, _extension(path))
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    depth = '../' * path.count('/')
    os.symlink(f'{depth}.git/annex/objects/Xx/Yy/{key}/{key}', target)
    if present:
        obj = root / '.git' / 'annex' / 'objects' / 'Xx' / 'Yy' / key / key
        obj.parent.mkdir(parents=True)
        obj.write_bytes(data)
    return key


def _template(root: Path, git, rows: str | None = None) -> Path:
    root.mkdir(parents=True)
    git(root, 'init', '-q')
    for path, text in TEXT.items():
        (root / path).write_text(text)
    _annex(root, 'tpl-Test_res-1_T1w.nii.gz', b'T1w')
    _annex(root, 'cohort-1/tpl-Test_cohort-1_res-1_T2w.nii.gz', b'T2w')
    (root / '.github').mkdir()
    (root / '.github' / 'ci.yml').write_text('on: push\n')
    os.symlink('template_description.json', root / 'alias.json')  # not annexed: left out
    if rows is not None:
        (root / '.renames.tsv').write_text(rows)
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'Template')
    return root


def _v2_zip(path: Path, snapshot: Snapshot, root_rows: list[tuple[str, str]]) -> Path:
    """A v2 skeleton: text files, empty stubs for annexed files, manifest and renames."""
    with zipfile.ZipFile(path, 'w') as archive:
        lines = ['path\tsize\tmd5']
        for rel, entry in sorted(snapshot.entries.items()):
            archive.writestr(f'{T}/{rel}', entry.content or b'')
            lines.append(f'{T}/{rel}\t{entry.size}\t{entry.md5}')
        archive.writestr('.templateflow/manifest.tsv', '\n'.join(lines) + '\n')
        archive.writestr(
            'renames.tsv',
            ''.join(f'{a}\t{b}\n' for a, b in [('old_path', 'new_path')] + root_rows),
        )
    return path


def test_read_rows():
    text = 'old_path\tnew_path\na.nii.gz\tb.nii.gz\r\nc.json\tn/a\nbroken\n\n'
    assert read_rows(text) == (('a.nii.gz', 'b.nii.gz'), ('c.json', 'n/a'))


def test_load_checkout(tmp_path, git):
    root = _template(tmp_path / T, git, 'old_path\tnew_path\nx_T1w.nii.gz\tn/a\n')
    snap = load_checkout(root)
    assert snap.name == T
    assert sorted(snap.entries) == [
        'cohort-1/tpl-Test_cohort-1_res-1_T2w.nii.gz',
        'template_description.json',
        'tpl-Test_atlas-A_dseg.tsv',
        'tpl-Test_res-1_T1w.nii.gz',
    ]
    t1w = snap.entries['tpl-Test_res-1_T1w.nii.gz']
    assert (t1w.size, t1w.md5, t1w.annexed, t1w.mode) == (
        3,
        hashlib.md5(b'T1w').hexdigest(),
        True,
        '120000',
    )
    desc = snap.entries['template_description.json']
    assert desc.content == DESCRIPTION.encode()
    assert desc.md5 == hashlib.md5(DESCRIPTION.encode()).hexdigest()
    assert snap.rows == (('x_T1w.nii.gz', 'n/a'),)
    assert snap.origin['commit'] == git(root, 'rev-parse', 'HEAD').strip()


def test_unlocked_pointer(tmp_path, git):
    root = tmp_path / T
    root.mkdir()
    git(root, 'init', '-q')
    key = _key(b'data')
    (root / 'tpl-Test_res-1_T1w.nii.gz').write_text(f'/annex/objects/{key}\n')
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'Unlocked')
    entry = load_checkout(root).entries['tpl-Test_res-1_T1w.nii.gz']
    assert (entry.size, entry.md5, entry.annexed) == (4, hashlib.md5(b'data').hexdigest(), True)


def test_fingerprint(tmp_path, git):
    root = _template(tmp_path / T, git, 'old_path\tnew_path\nx_T1w.nii.gz\ty_T1w.nii.gz\n')
    base = load_checkout(root)
    assert base.fingerprint().startswith('tfm1:')

    # The skeleton zip gives the same fingerprint (rows come from the root renames.tsv)
    rows = [(f'{T}/x_T1w.nii.gz', f'{T}/y_T1w.nii.gz'), ('tpl-Other/a.nii.gz', 'n/a')]
    zipped = load_v2_zip(_v2_zip(tmp_path / 'skel.zip', base, rows))[T]
    assert zipped.fingerprint() == base.fingerprint()
    assert zipped.entries['template_description.json'].content == DESCRIPTION.encode()
    assert zipped.entries['tpl-Test_res-1_T1w.nii.gz'].annexed

    # Hidden files do not count; contents and rows do
    (root / '.github' / 'ci.yml').write_text('on: pull_request\n')
    git(root, 'commit', '-q', '-am', 'CI')
    assert load_checkout(root).fingerprint() == base.fingerprint()
    assert load_checkout(root, 'HEAD~1').fingerprint() == base.fingerprint()
    (root / 'tpl-Test_atlas-A_dseg.tsv').write_text('index\tname\n1\tB\n')
    git(root, 'commit', '-q', '-am', 'Table')
    changed = load_checkout(root)
    assert changed.fingerprint() != base.fingerprint()
    renamed = Snapshot(T, base.entries, (('x_T1w.nii.gz', 'n/a'),))
    assert renamed.fingerprint() != base.fingerprint()


def test_needed():
    def snapshot(description: dict | None) -> Snapshot:
        entries = {
            name: Entry(1, 'a' * 32)
            for name in (
                'tpl-Test_res-1_T1w.nii.gz',
                'tpl-Test_T1w.nii.gz',
                'tpl-Test_T2w.nii',
                'tpl-Test_res-iso4mm_T1w.nii.gz',
                'tpl-Test_res-1_probseg.nii.gz',
                'tpl-Test_res-1_label-GM_probseg.nii.gz',
                'tpl-Test_hemi-L_den-32k_roi.shape.gii',
                'tpl-Test_hemi-L_den-32k_sulc.shape.gii',
                'tpl-Test_hemi-L_den-32k_label.gii',
                'tpl-Test_hemi-L_den-32k_desc-vaavg_midthickness.shape.gii',
                'scripts/make_template.py',
            )
        }
        if description is not None:
            data = json.dumps(description).encode()
            entries['template_description.json'] = Entry(len(data), 'b' * 32, data)
        return Snapshot(T, entries)

    # Every volume (its grid decides its res key), and GIFTI files the rule set cannot place
    assert needed(snapshot({'res': {'1': {}}})) == [
        'tpl-Test_T1w.nii.gz',
        'tpl-Test_T2w.nii',
        'tpl-Test_hemi-L_den-32k_label.gii',
        'tpl-Test_hemi-L_den-32k_roi.shape.gii',
        'tpl-Test_res-1_T1w.nii.gz',
        'tpl-Test_res-1_label-GM_probseg.nii.gz',
        'tpl-Test_res-1_probseg.nii.gz',
        'tpl-Test_res-iso4mm_T1w.nii.gz',
    ]
    assert needed(snapshot({})) == needed(snapshot(None)) == needed(snapshot({'res': {'1': {}}}))


def test_index():
    header = Header(
        path=f'{T}/tpl-Test_T1w.nii.gz',
        md5='a' * 32,
        format='nifti1',
        shape=(10, 12, 10, 3),
        zooms=(1.0, 1.0, 1.5),
        origin=(-5.0, -6.25, -5.0),
        dtype='float32',
        intent='none',
    )
    mesh = Header(
        path=f'{T}/tpl-Test_hemi-L_midthickness.surf.gii',
        md5='b' * 32,
        format='gifti',
        shape=(100, 3),
        dtype='float32',
        intent='NIFTI_INTENT_POINTSET',
        arrays=2,
    )
    text = dump([mesh, header])
    assert text.splitlines()[1].startswith(f'{T}/tpl-Test_T1w.nii.gz\t')
    assert load(text) == {header.path: header, mesh.path: mesh}
    assert dump(load(text).values()) == text
    assert header.volumes == 3 and mesh.volumes == 1
    assert header.grid() == {
        'zooms': [1.0, 1.0, 1.5],
        'shape': [10, 12, 10],
        'origin': [-5.0, -6.25, -5.0],
    }
    assert mesh.grid() is None

    index = HeaderIndex(load(text))
    assert index.get(header.path, 'a' * 32) == (header, 'ok')
    assert index.get(header.path, 'c' * 32) == (None, 'stale')
    assert index.get(f'{T}/other.nii.gz', 'a' * 32) == (None, 'missing')


def test_bundled_headers(skeleton_v2):
    """The facts shipped with tfmanager cover the files the Archive's migration needs."""
    wanted = {}
    for name, snapshot in load_v2_zip(skeleton_v2).items():
        for path in needed(snapshot):
            wanted[f'{name}/{path}'] = snapshot.entries[path].md5
    assert len(wanted) == 1599
    index = HeaderIndex.bundled()
    assert Counter(index.get(path, md5)[1] for path, md5 in wanted.items()) == {'ok': 1599}
    assert sorted(index.headers) == sorted(wanted)


nb = pytest.importorskip('nibabel')
np = pytest.importorskip('numpy')


def _nifti(path: Path, shape, zooms, klass=None) -> Path:
    klass = klass or nb.Nifti1Image
    affine = np.diag([*zooms, 1.0])
    affine[:3, 3] = [-5.0, -6.25, -5.5]
    img = klass(np.zeros(shape, dtype='int16'), affine)
    img.header.set_xyzt_units('mm')
    path.parent.mkdir(parents=True, exist_ok=True)
    img.to_filename(path)
    return path


def _gifti(path: Path) -> Path:
    coords = nb.gifti.GiftiDataArray(
        np.zeros((5, 3), dtype='float32'), intent='NIFTI_INTENT_POINTSET'
    )
    faces = nb.gifti.GiftiDataArray(
        np.zeros((2, 3), dtype='int32'), intent='NIFTI_INTENT_TRIANGLE'
    )
    nb.save(nb.gifti.GiftiImage(darrays=[coords, faces]), path)
    return path


def test_read_header(tmp_path):
    from tfmanager.images import grid

    path = _nifti(tmp_path / 'a.nii.gz', (4, 5, 6), (1.0, 1.0, 1.5))
    facts = read_header(path)
    assert facts['format'] == 'nifti1'
    assert facts['shape'] == (4, 5, 6)
    assert facts['dtype'] == 'int16'
    expected = grid(nb.load(path))
    assert [list(facts['zooms']), list(facts['shape']), list(facts['origin'])] == [
        expected['zooms'],
        expected['shape'],
        expected['origin'],
    ]

    path = _nifti(tmp_path / 'b.nii.gz', (4, 5, 6, 3), (2.0, 2.0, 2.0), nb.Nifti2Image)
    facts = read_header(path)
    assert (facts['format'], facts['shape'], facts['zooms']) == (
        'nifti2',
        (4, 5, 6, 3),
        (2.0, 2.0, 2.0),
    )
    header = Header(path='p', md5='m', **facts)
    assert header.volumes == 3

    facts = read_header(_gifti(tmp_path / 'c.surf.gii'))
    assert facts == {
        'format': 'gifti',
        'shape': (5, 3),
        'dtype': 'float32',
        'intent': 'NIFTI_INTENT_POINTSET',
        'arrays': 2,
    }


def test_cli_headers_unlocked(tmp_path, git):
    """An unlocked annexed file without its content is listed as missing, not read."""
    archive = tmp_path / 'archive'
    root = archive / T
    root.mkdir(parents=True)
    git(root, 'init', '-q')
    (root / 'template_description.json').write_text(DESCRIPTION)
    key = _key(b'absent')
    (root / 'tpl-Test_T1w.nii.gz').write_text(f'/annex/objects/{key}\n')
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'Unlocked')
    runner = CliRunner()
    result = runner.invoke(cli, ['migrate', 'headers', str(archive), '--needs'])
    assert (result.exit_code, result.stdout) == (0, f'{T}/tpl-Test_T1w.nii.gz\n')
    result = runner.invoke(cli, ['migrate', 'headers', str(archive)])
    assert result.exit_code == 1
    assert 'have no data' in result.stderr


def test_cli_headers(tmp_path, git):
    archive = tmp_path / 'archive'
    root = archive / T
    root.mkdir(parents=True)
    git(root, 'init', '-q')
    (root / 'template_description.json').write_text(DESCRIPTION)
    volume = _nifti(tmp_path / 'data' / 'v.nii.gz', (4, 5, 6), (1.0, 1.0, 1.0)).read_bytes()
    mesh = _gifti(tmp_path / 'data' / 'm.surf.gii').read_bytes()
    _annex(root, 'tpl-Test_T1w.nii.gz', volume, present=True)
    _annex(root, 'tpl-Test_hemi-L_den-32k_sulc.shape.gii', b'not needed')
    key = _annex(root, 'tpl-Test_hemi-L_label.gii', mesh)
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'Template')

    runner = CliRunner()
    result = runner.invoke(cli, ['migrate', 'headers', str(archive), '--needs'])
    assert result.exit_code == 0
    assert result.stdout == f'{T}/tpl-Test_hemi-L_label.gii\n'
    assert '2 files needed, 1 without data' in result.stderr
    result = runner.invoke(cli, ['migrate', 'headers', str(archive)])
    assert result.exit_code == 1

    # Unreadable data: an error naming the file in the template
    obj = root / '.git' / 'annex' / 'objects' / 'Xx' / 'Yy' / key / key
    obj.parent.mkdir(parents=True)
    obj.write_bytes(b'not GIFTI')
    result = runner.invoke(cli, ['migrate', 'headers', str(archive)])
    assert result.exit_code == 2
    assert f'{T}/tpl-Test_hemi-L_label.gii' in result.stderr

    obj.write_bytes(mesh)
    out = tmp_path / 'headers.tsv'
    result = runner.invoke(cli, ['migrate', 'headers', str(archive), '-o', str(out)])
    assert result.exit_code == 0, result.output
    facts = load(out.read_text())
    assert sorted(facts) == [f'{T}/tpl-Test_T1w.nii.gz', f'{T}/tpl-Test_hemi-L_label.gii']
    assert facts[f'{T}/tpl-Test_T1w.nii.gz'].md5 == hashlib.md5(volume).hexdigest()
    assert facts[f'{T}/tpl-Test_hemi-L_label.gii'].intent == 'NIFTI_INTENT_POINTSET'


def _segmentation(path: Path, data, slope: float | None = None) -> Path:
    img = nb.Nifti1Image(np.asarray(data, dtype='uint8' if slope else 'int16'), np.eye(4))
    if slope:
        img.header.set_slope_inter(slope, 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.to_filename(path)
    return path


def _label_gifti(path: Path, values, labels) -> Path:
    table = nb.gifti.GiftiLabelTable()
    for key, name, rgba in labels:
        label = nb.gifti.GiftiLabel(key, *rgba)
        label.label = name
        table.labels.append(label)
    array = nb.gifti.GiftiDataArray(np.asarray(values, dtype='int32'), intent='NIFTI_INTENT_LABEL')
    path.parent.mkdir(parents=True, exist_ok=True)
    nb.save(nb.gifti.GiftiImage(darrays=[array], labeltable=table), path)
    return path


def test_read_labels(tmp_path):
    from tfmanager.migrate.labels import read_labels

    facts, table = read_labels(_segmentation(tmp_path / 'a.nii.gz', [[[0, 3], [5, 3]]]))
    assert facts == {'values': frozenset({0, 3, 5}), 'rounding': 0.0} and table is None
    # Labels stored with a scale factor read as near-integers: kept, rounded
    facts, _ = read_labels(_segmentation(tmp_path / 'b.nii.gz', [[[0, 85, 170]]], 1 / 85 + 1e-4))
    assert facts['values'] == {0, 1, 2} and 0 < facts['rounding'] < 0.05
    # Not labels
    facts, _ = read_labels(_segmentation(tmp_path / 'c.nii.gz', [[[0, 1, 2]]], 0.5))
    assert facts == {'values': None, 'rounding': 0.5}
    path = _label_gifti(
        tmp_path / 'd.label.gii',
        [-1, 0, 1, 1],
        [(1, ' A ', (1.0, 0.0, 0.0, 1.0)), (0, 'unknown', (0.1, 0.02, 0.1, 0.0))],
    )
    facts, table = read_labels(path)
    assert facts['values'] == {-1, 0, 1}
    assert table == [(0, 'unknown', '#1a051a'), (1, 'A', '#ff0000')]
    with pytest.raises(ValueError, match='e.nii.gz'):
        read_labels(tmp_path / 'e.nii.gz')


def test_labels_table_roundtrip():
    from tfmanager.migrate.labels import LabelIndex, Labels, dump, load, table_id

    rows = [(0, 'unknown', '#000000'), (1, 'A', '#ff0000')]
    tid = table_id(rows)
    found = [
        Labels(f'{T}/b_dseg.label.gii', 'b' * 32, frozenset({0, 1}), 0.0, tid),
        Labels(f'{T}/a_dseg.nii.gz', 'a' * 32, frozenset({0, 1, 2, 7}), 0.0118),
        Labels(f'{T}/c_dseg.nii.gz', 'c' * 32, None, 0.5),
    ]
    text, tables = dump(found, {tid: rows})
    assert text.splitlines()[1:] == [
        f'{T}/a_dseg.nii.gz\t{"a" * 32}\t0-2,7\t0.0118\tn/a',
        f'{T}/b_dseg.label.gii\t{"b" * 32}\t0-1\tn/a\t{tid}',
        f'{T}/c_dseg.nii.gz\t{"c" * 32}\tn/a\t0.5\tn/a',
    ]
    labels, back = load(text, tables)
    assert labels == {lab.path: lab for lab in found} and back == {tid: rows}
    index = LabelIndex(labels, back)
    assert index.get(f'{T}/a_dseg.nii.gz', 'a' * 32)[1] == 'ok'
    assert index.get(f'{T}/a_dseg.nii.gz', 'x' * 32) == (None, 'stale')
    assert index.get(f'{T}/z_dseg.nii.gz', None) == (None, 'missing')


def test_bundled_labels(skeleton_v2):
    """The label facts shipped with tfmanager cover every segmentation of the Archive."""
    from tfmanager.migrate.labels import LabelIndex
    from tfmanager.migrate.labels import needed as needed_labels

    wanted = {}
    for name, snapshot in load_v2_zip(skeleton_v2).items():
        for path in needed_labels(snapshot):
            wanted[f'{name}/{path}'] = snapshot.entries[path].md5
    assert len(wanted) == 306
    index = LabelIndex.bundled()
    assert Counter(index.get(path, md5)[1] for path, md5 in wanted.items()) == {'ok': 306}
    assert sorted(index.labels) == sorted(wanted)
    used = {lab.table for lab in index.labels.values() if lab.table}
    assert used == set(index.tables) and len(used) == 77


def test_cli_labels(tmp_path, git):
    from tfmanager.migrate.labels import LabelIndex

    archive = tmp_path / 'archive'
    root = archive / T
    root.mkdir(parents=True)
    git(root, 'init', '-q')
    (root / 'template_description.json').write_text(DESCRIPTION)
    volume = _segmentation(tmp_path / 'data' / 'v.nii.gz', [[[0, 2]]]).read_bytes()
    surface = _label_gifti(
        tmp_path / 'data' / 's.label.gii', [0, 1], [(1, 'A', (1.0, 0.0, 0.0, 1.0))]
    ).read_bytes()
    _annex(root, 'tpl-Test_atlas-A_res-1_dseg.nii.gz', volume, present=True)
    _annex(root, 'tpl-Test_res-1_T1w.nii.gz', b'not needed')
    _annex(root, 'tpl-Test_hemi-L_atlas-A_den-1k_dseg.label.gii', surface)
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'Template')

    runner = CliRunner()
    result = runner.invoke(cli, ['migrate', 'labels', str(archive)])
    assert result.exit_code == 2 and 'Give -o DIR' in result.output
    result = runner.invoke(cli, ['migrate', 'labels', str(archive), '--needs'])
    assert result.exit_code == 0
    assert result.stdout == f'{T}/tpl-Test_hemi-L_atlas-A_den-1k_dseg.label.gii\n'
    assert '2 files needed, 1 without data' in result.stderr
    out = tmp_path / 'facts'
    result = runner.invoke(cli, ['migrate', 'labels', str(archive), '-o', str(out)])
    assert result.exit_code == 1

    objects = root / '.git' / 'annex' / 'objects' / 'Xx' / 'Yy'
    key = _key(surface, '.gii')
    obj = objects / key / key
    obj.parent.mkdir(parents=True)
    obj.write_bytes(b'not GIFTI')
    result = runner.invoke(cli, ['migrate', 'labels', str(archive), '-o', str(out)])
    assert result.exit_code == 2
    assert f'{T}/tpl-Test_hemi-L_atlas-A_den-1k_dseg.label.gii' in result.stderr

    obj.write_bytes(surface)
    result = runner.invoke(cli, ['migrate', 'labels', str(archive), '-o', str(out)])
    assert result.exit_code == 0, result.output
    index = LabelIndex.from_files(out / 'labels-2.0.0.tsv', out / 'labeltables-2.0.0.tsv')
    facts = index.labels[f'{T}/tpl-Test_atlas-A_res-1_dseg.nii.gz']
    assert facts.values == {0, 2} and facts.md5 == hashlib.md5(volume).hexdigest()
    gifti = index.labels[f'{T}/tpl-Test_hemi-L_atlas-A_den-1k_dseg.label.gii']
    assert index.tables[gifti.table] == [(1, 'A', '#ff0000')]
