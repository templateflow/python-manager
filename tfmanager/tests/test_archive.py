"""The Archive: TF8xx checks, and a legacy snapshot of the real Archive."""

from __future__ import annotations

import os
import urllib.request
from collections import Counter
from pathlib import Path

import pytest

from tfmanager.validate import check_archive, validate_path

#: A skeleton of the Archive (python-client, 2026-12-01), before TemplateFlow 2.0
SKELETON_SHA = '597b047fe7264923c9ce768216056c22c848e367'
SKELETON_URL = (
    f'https://raw.githubusercontent.com/templateflow/python-client/{SKELETON_SHA}'
    '/templateflow/conf/templateflow-skel.zip'
)
#: Issues of the legacy Archive (they reproduce the audit of 2026-12-02)
SNAPSHOT = {
    'TF102': 2,  # tpl-SUIT stat-confidence
    'TF103': 1153,
    'TF105': 1,  # res-iso4mm
    'TF106': 1,
    'TF108': 831,  # NMT31Sym boundary meshes
    'TF113': 14,
    'TF203': 2,  # template_sample.tsv
    'TF504': 6,
    'TF117': 278,  # res-0N file names and res keys
}


@pytest.fixture(scope='module')
def skeleton(tmp_path_factory) -> Path:
    cache = Path(os.getenv('TFMGR_TEST_CACHE', tmp_path_factory.mktemp('skel')))
    target = cache / f'templateflow-skel-{SKELETON_SHA[:7]}.zip'
    if not target.exists():
        try:
            urllib.request.urlretrieve(SKELETON_URL, target)
        except OSError as exc:  # pragma: no cover
            pytest.skip(f'Cannot download the skeleton: {exc}')
    return target


def test_legacy_snapshot(skeleton):
    issues, meta = validate_path(skeleton, mode='legacy')
    assert meta['mode'] == 'legacy'
    assert [i for i in issues if i.severity == 'error'] == []
    counts = Counter(i.code for i in issues)
    assert {code: counts[code] for code in SNAPSHOT} == SNAPSHOT


def test_strict_archive_fails(skeleton):
    issues, _ = validate_path(skeleton, mode='strict')
    assert sum(i.severity == 'error' for i in issues) > 1000


def _archive(tmp_path, templates=('A', 'B'), registered=('A', 'B')):
    for label in templates:
        tpl = tmp_path / f'tpl-{label}'
        tpl.mkdir()
        (tpl / 'template_description.json').write_text(
            f'{{"Identifier": "{label}", "Name": "{label}"}}'
        )
    (tmp_path / '.gitmodules').write_text(
        ''.join(
            f'[submodule "tpl-{x}"]\n\tpath = tpl-{x}\n\turl = https://x/tpl-{x}\n'
            for x in registered
        )
    )
    return tmp_path


def test_archive_mode_follows_root_description(tmp_path):
    root = _archive(tmp_path)
    issues, _ = validate_path(root)
    assert {i.severity for i in issues if i.code == 'TF801'} == {'info'}
    (root / 'dataset_description.json').write_text('{"TemplateFlowVersion": "2.0.0"}')
    issues, _ = validate_path(root)
    assert {i.severity for i in issues if i.code == 'TF801'} == {'error'}


def test_submodules(tmp_path):
    codes = {i.code for i in check_archive(_archive(tmp_path, registered=('A',)))}
    assert 'TF802' in codes


def test_transform_targets(tmp_path):
    root = _archive(tmp_path)
    (root / 'tpl-A' / 'tpl-A_from-C_mode-image_xfm.h5').write_text('')
    (root / 'tpl-A' / 'tpl-A_from-B+1_mode-image_xfm.h5').write_text('')
    found = [i.message for i in check_archive(root) if i.code == 'TF803']
    assert sorted(found) == ['B+1: tpl-B has no cohort 1.', 'C: no tpl-C in the Archive.']


def test_templates_table(tmp_path):
    from tfmanager.generate import templates_table

    root = _archive(tmp_path)
    assert 'TF801' in {i.code for i in check_archive(root)}
    (root / 'templates.tsv').write_text(templates_table({'A': {'Name': 'A'}, 'B': {'Name': 'B'}}))
    assert 'TF801' not in {i.code for i in check_archive(root)}


def test_renames(tmp_path):
    root = _archive(tmp_path)
    (root / 'tpl-A' / 'tpl-A_res-1_T1w.nii.gz').write_text('')
    (root / 'tpl-B' / 'y').write_text('')
    (root / 'renames.tsv').write_text(
        'old_path\tnew_path\n'
        'tpl-A/tpl-A_res-01_T1w.nii.gz\ttpl-A/tpl-A_res-1_T1w.nii.gz\n'
        'tpl-A/tpl-A_desc-old_T1w.nii.gz\tn/a\n'
        'tpl-A/tpl-A_desc-bad_T1w.nii.gz\tpurge\n'
        'tpl-B/x\ttpl-B/y\n'
    )
    assert [i.message for i in check_archive(root) if i.code == 'TF804'] == []


@pytest.mark.parametrize(
    ('rows', 'message'),
    [
        ('tpl-A/tpl-A_res-1_T1w.nii.gz\tn/a\n', 'still exists'),
        ('tpl-A/x\ttpl-A/y\n', 'tpl-A/y does not exist'),
        ('tpl-A/x\ttpl-B/y\n', 'not a path in tpl-A'),
        ('tpl-A/x\tremoved\n', 'not a path in tpl-A'),
        ('x\tn/a\n', 'template directory'),
        ('tpl-A/x\tn/a\ntpl-A/x\tpurge\n', 'listed twice'),
        ('tpl-A/x\n', 'two non-empty cells'),
        ('tpl-B/x\ttpl-B/y\ntpl-B/y\ttpl-B/z\n', 'itself an old path'),
    ],
)
def test_renames_errors(tmp_path, rows, message):
    root = _archive(tmp_path)
    (root / 'tpl-A' / 'tpl-A_res-1_T1w.nii.gz').write_text('')
    (root / 'renames.tsv').write_text('old_path\tnew_path\n' + rows)
    messages = [i.message for i in check_archive(root) if i.code == 'TF804']
    assert any(message in m for m in messages), messages


def test_renames_header(tmp_path):
    root = _archive(tmp_path)
    (root / 'renames.tsv').write_text('old_path\tnew_path\tdate\n')
    assert any('header' in i.message for i in check_archive(root) if i.code == 'TF804')


def test_collect_archive():
    from tfmanager.generate import collect_archive
    from tfmanager.tree import MappingTree

    index = collect_archive(
        [
            MappingTree(
                'tpl-A',
                {
                    'template_description.json': '{"Name": "A"}',
                    'tpl-A_res-1_atlas-Z_dseg.nii.gz': None,
                    'tpl-A_res-1_atlas-B_dseg.nii.gz': None,
                    'tpl-A_atlas-Z_dseg.tsv': 'index\tname\n',
                    'tpl-A_from-B+1_mode-image_xfm.h5': None,
                    '.hidden/tpl-A_atlas-H_dseg.tsv': '',
                },
            ),
            MappingTree(
                'tpl-B', {'template_description.json': 'not JSON', 'tpl-B_atlas-Q_dseg.tsv': ''}
            ),
            MappingTree('tpl-C', {'tpl-C_atlas-Q_dseg.tsv': ''}),
        ]
    )
    assert index.descriptions == {'A': {'Name': 'A'}}
    assert index.atlases == {'A': ['Z', 'B']}
    assert index.targets == [('tpl-A/tpl-A_from-B+1_mode-image_xfm.h5', 'B+1')]


def test_renames_problems():
    from tfmanager.validate.archive import renames_problems

    text = 'old_path\tnew_path\ntpl-A/x\ttpl-A/y\n'
    assert renames_problems(text, lambda path: path == 'tpl-A/x') == [
        'row 2: tpl-A/x still exists.',
        'row 2: tpl-A/y does not exist.',
    ]
    assert renames_problems(text, lambda path: True, installed=lambda template: False) == []
    assert renames_problems('', lambda path: True) == ['The header must be old_path<TAB>new_path.']
