"""The Archive: TF8xx checks, and a legacy snapshot of the real Archive."""

from __future__ import annotations

import shutil
from collections import Counter

import pytest

from tfmanager.validate import check_archive, validate_path

#: Issues of the legacy Archive (they reproduce the audit of 2026-12-02)
SNAPSHOT = {
    'TF102': 0,  # tpl-SUIT stat-confidence: stat is an entity since rc10
    'TF103': 1153,
    'TF105': 1,  # res-iso4mm
    'TF106': 1,
    'TF108': 831,  # NMT31Sym boundary meshes
    'TF113': 14,
    'TF118': 54,  # desc, seg and label that tell no file apart
    'TF203': 2,  # template_sample.tsv
    'TF504': 6,
    'TF117': 278,  # res-0N file names and res keys
}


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


def _docs_archive(tmp_path):
    """Templates A and B both hold atlas Smith2020 (A's is CC-BY-SA-4.0); A links to its page."""
    root = _archive(tmp_path)
    for label in ('A', 'B'):
        (root / f'tpl-{label}' / f'tpl-{label}_atlas-Smith2020_res-1_dseg.nii.gz').write_text('')
    (root / 'tpl-A' / 'tpl-A_atlas-Smith2020_dseg.json').write_text('{"License": "CC-BY-SA-4.0"}')
    (root / 'tpl-A' / 'docs' / 'atlases').mkdir(parents=True)
    (root / 'tpl-A' / 'docs' / 'atlases' / 'Smith2020.md').write_text(
        '# Smith2020 in A\n\nThe atlas is described in `tf::docs/atlases/Smith2020.md`.\n'
    )
    for folder in ('atlases', 'licenses'):
        (root / 'docs' / folder).mkdir(parents=True)
    (root / 'docs' / 'atlases' / 'Smith2020.md').write_text('# Smith2020\n')
    (root / 'docs' / 'licenses' / 'CC-BY-SA-4.0.txt').write_text('Attribution-ShareAlike\n')
    return root


def _docs_issues(root):
    return sorted((i.code, i.path, i.message) for i in check_archive(root) if i.code > 'TF804')


def test_docs_clean(tmp_path):
    assert _docs_issues(_docs_archive(tmp_path)) == []


def test_global_license_texts(tmp_path):
    root = _docs_archive(tmp_path)
    licenses = root / 'docs' / 'licenses'
    (licenses / 'CC-BY-SA-4.0.txt').unlink()
    (licenses / 'CC0-1.0.txt').write_text('CC0\n')
    (licenses / 'LicenseRef-Lab.txt').write_text('Terms\n')
    (licenses / 'MIT.txt').write_text('Copyright (c) 2016 Lab\n')
    assert _docs_issues(root) == [
        (
            'TF805',
            'docs/licenses/CC-BY-SA-4.0.txt',
            'CC-BY-SA-4.0 is used by tpl-A, but its text is missing.',
        ),
        ('TF806', 'docs/licenses/CC0-1.0.txt', 'CC0-1.0 is not used by part of any template.'),
        (
            'TF806',
            'docs/licenses/LicenseRef-Lab.txt',
            'The text of LicenseRef-Lab is not SPDX-listed: it belongs to the template that uses'
            ' it.',
        ),
        (
            'TF806',
            'docs/licenses/MIT.txt',
            'The text of MIT names its copyright holder: it belongs to the template that uses it.',
        ),
    ]


def test_tf_uri_targets(tmp_path):
    root = _docs_archive(tmp_path)
    page = root / 'tpl-B' / 'README.md'
    page.write_text('See tf::docs/atlases/Jones2021.md, tf:A:README.md and tf:C:README.md.\n')
    missing = ['tf::docs/atlases/Jones2021.md', 'tf:A:README.md']
    assert _docs_issues(root) == [
        ('TF807', 'tpl-B/README.md', f'{uri}: no such file in the Archive.') for uri in missing
    ]


def test_global_atlas_pages(tmp_path):
    root = _docs_archive(tmp_path)
    (root / 'tpl-B' / 'tpl-B_atlas-Smith2020_res-1_dseg.nii.gz').unlink()
    (root / 'docs' / 'atlases' / 'Jones2021.md').write_text('# Jones2021\n')
    assert _docs_issues(root) == [
        (
            'TF808',
            'docs/atlases/Jones2021.md',
            'Jones2021: no template holds it; its description belongs to the template.',
        ),
        (
            'TF808',
            'docs/atlases/Jones2021.md',
            'No template page points to it (tf::docs/atlases/Jones2021.md).',
        ),
        (
            'TF808',
            'docs/atlases/Smith2020.md',
            'Smith2020: one template holds it; its description belongs to the template.',
        ),
    ]


def test_docs_with_uninstalled_template(tmp_path):
    """What no template uses cannot be told while a template is not installed."""
    root = _docs_archive(tmp_path)
    (root / 'docs' / 'licenses' / 'CC0-1.0.txt').write_text('CC0\n')
    for path in sorted((root / 'tpl-B').iterdir()):
        path.unlink()
    assert _docs_issues(root) == []


def test_docs_with_absent_template(tmp_path):
    """A registered template whose folder is absent leaves the Archive incomplete too."""
    root = _docs_archive(tmp_path)
    (root / 'docs' / 'licenses' / 'CC0-1.0.txt').write_text('CC0\n')
    shutil.rmtree(root / 'tpl-B')
    assert [i.code for i in check_archive(root) if i.code == 'TF802'] == ['TF802']
    assert _docs_issues(root) == []
