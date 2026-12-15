"""Each rule on a template that breaks it, and only it."""

from __future__ import annotations

import pytest

from tfmanager import licenses
from tfmanager.tests.conftest import (
    ATLASES_TSV,
    LABEL,
    LICENSE,
    README,
    description,
    make_tree,
    with_description,
)
from tfmanager.validate import validate_template

T = f'tpl-{LABEL}'


def codes(tree, mode='strict', severities=('error', 'warning')) -> set[str]:
    return {i.code for i in validate_template(tree, mode=mode) if i.severity in severities}


def test_valid_template(tree):
    issues = validate_template(tree, mode='strict')
    assert [i for i in issues if i.severity != 'info'] == []


def test_auto_mode_is_strict_for_2_0(tree):
    assert codes(tree, mode='auto') == set()


def test_auto_mode_is_legacy_before_2_0():
    tree = with_description(TemplateFlowVersion='1.0.0')
    issues = validate_template(tree, mode='auto')
    assert {(i.code, i.severity) for i in issues} == {('TF314', 'info')}


# (files to add or remove, expected code)
NAME_CASES = [
    ({f'{T}_res-1_atlas-Smith2020_dseg.nii.gz': None}, 'TF103'),
    ({'tpl-Other_res-1_T1w.nii.gz': None}, 'TF101'),
    ({f'{T}_res-1_res-2_T1w.nii.gz': None}, 'TF104'),
    ({f'{T}_res-1_run-1_T1w.nii.gz': None}, 'TF102'),
    ({f'{T}_res-iso4mm_T1w.nii.gz': None}, 'TF105'),
    ({f'{T}_res-1_desc-a_b_T1w.nii.gz': None}, 'TF100'),
    ({f'{T}_res-1_desc-brain.nii.gz': None}, 'TF108'),
    ({f'{T}_res-1_PET.nii.gz': None}, 'TF107'),
    ({f'{T}_res-1_T1w.mgz': None}, 'TF109'),
    ({f'{T}_hemi-L_den-32k_dparc.label.gii': None}, 'TF107'),
    ({f'{T}_hemi-L_den-32k_myelinmap.func.gii': None}, 'TF109'),
    ({f'{T}_hemi-L_den-32k_sulc.surf.gii': None}, 'TF110'),
    ({f'{T}_T2w.nii.gz': None}, 'TF111'),
    ({f'{T}_from-MNI152NLin6Asym_xfm.h5': None}, 'TF111'),
    (
        {f'{T}_atlas-v3_res-1_dseg.nii.gz': None, f'{T}_atlas-v3_dseg.tsv': 'index\tname\n1\ta\n'},
        'TF113',
    ),
    ({f'{T}_res-1_T1W.nii.gz': None}, 'TF115'),
    ({f'{T}_res-1_desc-a b_T1w.nii.gz': None}, 'TF116'),
    ({f'{T}_hemi-X_den-32k_sulc.shape.gii': None}, 'TF105'),
    ({f'{T}_label-a_b_probseg.nii.gz': None}, 'TF100'),
    ({f'{T}_res-01_T1w.nii.gz': None}, 'TF117'),
    ({f'{T}_atlas-Smith2020_scale-064_res-1_dseg.nii.gz': None}, 'TF117'),
    ({f'{T}_res-2_desc-fMRIPrep_boldref.nii.gz': None}, 'TF118'),
    ({f'{T}_hemi-L_den-32k_desc-a_probseg.shape.gii': None}, 'TF118'),
    ({f'{T}_hemi-L_den-32k_desc-a_dseg.shape.gii': None}, 'TF110'),
]


@pytest.mark.parametrize(
    'files',
    [
        # Masks keep desc; probabilistic segmentations keep label; desc-brain is kept
        [f'{T}_res-1_desc-head_mask.nii.gz'],
        [f'{T}_hemi-L_den-32k_label-cortex_probseg.shape.gii'],
        [f'{T}_res-1_desc-brain_T2w.nii.gz'],
        # Tissue maps keep desc-tissues
        [f'{T}_res-1_desc-tissues_dseg.nii.gz', f'{T}_res-1_atlas-A_dseg.nii.gz'],
        # desc tells files apart, across resolutions and hemispheres
        [f'{T}_res-1_desc-a_boldref.nii.gz', f'{T}_res-2_desc-b_boldref.nii.gz'],
        [f'{T}_res-1_desc-a_boldref.nii.gz', f'{T}_res-2_boldref.nii.gz'],
        # Average vertex areas of the midthickness (HCP va_avg) are valid in 2.0
        [
            f'{T}_hemi-L_den-32k_desc-vaavg_midthickness.shape.gii',
            f'{T}_hemi-L_den-32k_desc-x_midthickness.shape.gii',
        ],
    ],
)
def test_entities_kept(files):
    tree = make_tree(**dict.fromkeys(files))
    assert not {'TF110', 'TF118'} & codes(tree)


@pytest.mark.parametrize(('changes', 'code'), NAME_CASES)
def test_names(changes, code):
    assert code in codes(make_tree(**changes))


def test_order_suggestion():
    tree = make_tree(**{f'{T}_res-1_atlas-Smith2020_dseg.nii.gz': None})
    (issue,) = [i for i in validate_template(tree, mode='strict') if i.code == 'TF103']
    assert issue.suggestion == f'{T}_atlas-Smith2020_res-1_dseg.nii.gz'


def test_padding_suggestion():
    tree = make_tree(**{f'{T}_res-02_atlas-Smith2020_dseg.nii.gz': None})
    (issue,) = [i for i in validate_template(tree, mode='strict') if i.code == 'TF117']
    assert issue.suggestion == f'{T}_atlas-Smith2020_res-2_dseg.nii.gz'
    assert issue.severity == 'error'
    legacy = validate_template(tree, mode='legacy')
    assert {i.severity for i in legacy if i.code == 'TF117'} == {'warning'}


def test_unpadded_values_pass():
    tree = make_tree(**{f'{T}_res-10_T1w.nii.gz': None, f'{T}_res-0_T1w.nii.gz': None})
    assert 'TF117' not in codes(tree)


def test_legacy_downgrades_names():
    tree = make_tree(**{f'{T}_res-1_atlas-Smith2020_dseg.nii.gz': None})
    issues = validate_template(tree, mode='legacy')
    assert {i.severity for i in issues if i.code == 'TF103'} == {'warning'}


def test_legacy_pairs_only_in_legacy_mode():
    tree = make_tree(**{f'{T}_hemi-L_den-32k_myelinmap.func.gii': None})
    assert 'TF109' in codes(tree)
    assert not {'TF109', 'TF110'} & codes(
        tree, mode='legacy', severities=('error', 'warning', 'info')
    )


@pytest.mark.parametrize(
    ('new', 'message'),
    [
        ('x.nii.gz', 'Renamed to x.nii.gz.'),
        ('n/a', 'Recorded as removed.'),
        ('purge', 'Recorded as purged.'),
    ],
)
def test_renamed_file(new, message):
    tree = make_tree(**{'.renames.tsv': f'old_path\tnew_path\n{T}_res-1_T1w.nii.gz\t{new}\n'})
    issues = [i for i in validate_template(tree, mode='strict') if i.code == 'TF112']
    assert [i.message for i in issues] == [message]


LAYOUT_CASES = [
    ({'anat/tpl-Test_res-1_T1w.nii.gz': None}, 'TF201'),
    ({f'cohort-1/{T}_res-1_T1w.nii.gz': None}, 'TF202'),
    ({f'{T}_cohort-1_res-1_T1w.nii.gz': None}, 'TF202'),
    ({'template_sample.tsv': 'participant_id\nsub-01\n'}, 'TF203'),
    ({'notes.txt': 'hello\n'}, 'TF203'),
    ({'docs/atlases/Smith 2020.md': 'x'}, 'TF203'),
    ({'docs/notes.txt': 'x'}, 'TF203'),
    ({'docs/My notes.md': 'x'}, 'TF203'),
]


@pytest.mark.parametrize(('changes', 'code'), LAYOUT_CASES)
def test_layout(changes, code):
    assert code in codes(make_tree(**changes))


def test_scripts_and_docs_allowed():
    tree = make_tree(
        **{
            'scripts/build.py': 'print()\n',
            'scripts/sub/x.sh': 'true\n',
            'docs/NMTv2-README.md': '# NMT v2\n',
        }
    )
    assert codes(tree) == set()


METADATA_CASES = [
    ({'Authors': ['Oscar Esteban']}, 'TF310'),
    ({'Curators': ['Esteban, O.']}, 'TF310'),
    ({'RRID': 'SCR_008796'}, 'TF312'),
    ({'Species': 'human'}, 'TF313'),
    ({'Species': ['Homo sapiens', 'Macaca mulatta']}, None),
    ({'ReferencesAndLinks': ['doi:10.1038/x']}, 'TF311'),
    ({'ReferencesAndLinks': ['https://dx.doi.org/10.1038/x']}, 'TF311'),
    ({'ReferencesAndLinks': ['https://www.templateflow.org']}, None),
    ({'BIDSVersion': '1.1.0'}, 'TF314'),
    ({'Name': None}, 'TF301'),
    ({'Identifier': 'Other'}, 'TF301'),
    ({'Funding': {'NIH': 'R01'}}, 'TF301'),
    ({'gender': 'x'}, 'TF309'),
    ({'res': {'1': description()['res']['1']}}, 'TF330'),
    ({'res': {**description()['res'], '3': description()['res']['1']}}, 'TF330'),
    ({'res': {'01': description()['res']['1'], '2': description()['res']['2']}}, 'TF330'),
    ({'cohort': {'1': {'age': [20, 40], 'units': 'years'}}}, 'TF332'),
    (
        {'cohort': {'1': {'age': [36, 44], 'units': 'weeks', 'age_reference': 'gestational'}}},
        'TF301',
    ),
    ({'res': {'01': description()['res']['1'], '2': description()['res']['2']}}, 'TF117'),
    (
        {'cohort': {'01': {'age': [20, 40], 'units': 'years', 'res': {'02': {}}}}},
        'TF117',
    ),
    ({'License': None}, 'TF501'),
    ({'License': 'CC-BY-4'}, 'TF502'),
    ({'License': 'GPL-2.0'}, 'TF503'),
    ({'License': 'GPL-2.0-only'}, 'TF508'),
]


def test_software_license_is_a_warning():
    tree = with_description(License='GPL-2.0-only')
    for mode in ('strict', 'legacy'):
        issues = validate_template(tree, mode=mode)
        assert {i.severity for i in issues if i.code == 'TF508'} == {'warning'}


@pytest.mark.parametrize(
    ('expression', 'software'),
    [
        ('GPL-2.0-or-later', ('GPL-2.0-or-later',)),
        ('LGPL-2.1-only', ('LGPL-2.1-only',)),
        ('MIT', ('MIT',)),
        ('MIT-0', ('MIT-0',)),
        ('BSD-3-Clause', ('BSD-3-Clause',)),
        ('0BSD', ('0BSD',)),
        ('Apache-2.0', ('Apache-2.0',)),
        ('MPL-2.0', ('MPL-2.0',)),
        ('ISC', ('ISC',)),
        ('CC-BY-4.0 AND MIT', ('MIT',)),
        ('CC-BY-4.0', ()),
        ('CC0-1.0', ()),
        ('ODbL-1.0', ()),
        ('PDDL-1.0', ()),
        ('LicenseRef-MIT-like', ()),
    ],
)
def test_software_licenses(expression, software):
    assert licenses.check(expression).software_only == software


@pytest.mark.parametrize(('changes', 'code'), METADATA_CASES)
def test_metadata(changes, code):
    found = codes(with_description(**changes)) - {'TF505'}
    if code is None:
        assert found == set()
    else:
        assert code in found


def test_invalid_json():
    assert 'TF300' in codes(make_tree(**{f'{T}_res-1_T1w.json': '{"a": 1,}'}))


def test_missing_description():
    assert 'TF302' in codes(make_tree(**{'template_description.json': False}))


def test_local_path():
    tree = make_tree(**{f'{T}_res-1_T1w.json': '{"Sources": ["/home/me/data/t1.nii.gz"]}'})
    assert 'TF320' in codes(tree)


def test_entity_key():
    """TF321: a sidecar key that is an entity; an error in 2.0, a warning before."""
    table = f'{T}_atlas-X_dseg.json'
    bad = '{"hemi": {"Description": "The hemisphere."}, "notes": {"Description": "Notes."}}'
    for mode, severity in (('strict', 'error'), ('legacy', 'warning')):
        issues = validate_template(make_tree(**{table: bad}), mode=mode)
        assert [(i.severity, i.path, i.message) for i in issues if i.code == 'TF321'] == [
            (severity, table, 'Keys that are entities: hemi.')
        ]
    good = bad.replace('"hemi"', '"hemisphere"')
    assert 'TF321' not in codes(make_tree(**{table: good}))


def test_readme():
    assert 'TF340' in codes(make_tree(**{'README.md': False}))
    assert 'TF341' in codes(make_tree(**{'README.md': '# Test\n\nTODO\n'}))


def test_cohort_res_overrides():
    cohorts = {'1': {'age': [20, 40], 'units': 'years', 'res': {'1': {'shape': [11, 12, 10]}}}}
    from tfmanager.generate import cohorts_table

    tsv, sidecar = cohorts_table({'cohort': cohorts})
    tree = make_tree(
        **{
            'template_description.json': __import__('json').dumps(description(cohort=cohorts)),
            f'cohort-1/{T}_cohort-1_res-1_T1w.nii.gz': None,
            f'{T}_cohorts.tsv': tsv,
            f'{T}_cohorts.json': sidecar,
        }
    )
    assert codes(tree) == set()
    stale = make_tree(
        **{
            'template_description.json': __import__('json').dumps(description(cohort=cohorts)),
            f'cohort-1/{T}_cohort-1_res-1_T1w.nii.gz': None,
            f'{T}_cohorts.tsv': tsv.replace('20', '21'),
            f'{T}_cohorts.json': sidecar,
        }
    )
    assert 'TF410' in codes(stale)


TABLE_CASES = [
    ({f'{T}_atlas-Smith2020_dseg.tsv': False}, 'TF401'),
    ({f'{T}_res-1_desc-tissue_probseg.nii.gz': None}, 'TF407'),
    ({f'{T}_atlas-Smith2020_dseg.tsv': 'label\tname\n1\ta\n'}, 'TF402'),
    ({f'{T}_atlas-Smith2020_dseg.tsv': 'index\tname\n1\ta\n1\tb\n'}, 'TF403'),
    ({f'{T}_atlas-Smith2020_dseg.tsv': 'index\tname\n1.5\ta\n'}, 'TF403'),
    ({f'{T}_atlas-Smith2020_dseg.tsv': 'index\tname\tcolor\n1\ta\t255,0,0\n'}, 'TF404'),
    ({f'{T}_atlas-Smith2020_dseg.tsv': 'index\tname\tmapping\n1\ta\tGM\n'}, 'TF405'),
    ({f'{T}_atlas-Smith2020_dseg.tsv': 'index\tname\r\n1\ta\r\n'}, 'TF406'),
    ({f'{T}_atlas-Smith2020_dseg.tsv': 'index\tname\n1\t\n'}, 'TF406'),
    ({f'{T}_atlas-Smith2020_dseg.tsv': 'index\tname\tlobe\n1\ta\tfrontal\n'}, 'TF408'),
]


@pytest.mark.parametrize(('changes', 'code'), TABLE_CASES)
def test_tables(changes, code):
    assert code in codes(make_tree(**changes))


def test_lookup_inheritance():
    """A table at the top applies to the same atlas in a cohort folder."""
    tree = make_tree(
        **{
            f'{T}_res-1_desc-tissue_probseg.nii.gz': None,
            f'{T}_desc-tissue_probseg.tsv': 'index\tname\n0\tCSF\n1\tGM\n',
            f'{T}_res-1_desc-lobes_probseg.nii.gz': None,
            f'{T}_desc-lobes_probseg.tsv': 'index\tname\n0\tfrontal\n',
        }
    )
    assert codes(tree) == set()


def test_described_columns():
    tree = make_tree(
        **{
            f'{T}_atlas-Smith2020_dseg.tsv': 'index\tname\tlobe\n1\ta\tfrontal\n',
            f'{T}_atlas-Smith2020_dseg.json': '{"lobe": {"Description": "Lobe of the region"}}',
        }
    )
    assert codes(tree) == set()


LICENSE_CASES = [
    ({'LICENSE': False}, 'TF504'),
    ({'LICENSE': 'Creative Commons Attribution 4.0\n'}, 'TF505'),
    ({'LICENSE': 'SPDX-License-Identifier: CC0-1.0\n'}, 'TF505'),
    ({f'{T}_desc-SPM_res-1_T1w.json': '{"License": "LicenseRef-Lab"}'}, 'TF506'),
    ({f'{T}_desc-SPM_res-1_T1w.json': '{"License": "MIT"}'}, 'TF506'),
    (
        {
            f'{T}_desc-SPM_res-1_T1w.json': '{"License": "GPL-2.0-only"}',
            'docs/licenses/GPL-2.0-only.txt': 'GPL',
        },
        'TF508',
    ),
    ({'docs/licenses/MIT.txt': 'MIT'}, 'TF507'),
    ({'docs/licenses/LicenseRef-Lab.txt': 'Terms'}, 'TF507'),
    ({'README.md': README + 'See `tf::/docs/atlases/Smith2020.md`.\n'}, 'TF342'),
    ({'docs/atlases/Smith2020.md': 'Described in tf::docs/../x.md.\n'}, 'TF342'),
]


@pytest.mark.parametrize(('changes', 'code'), LICENSE_CASES)
def test_licenses(changes, code):
    assert code in codes(make_tree(**changes))


def test_part_license_with_text():
    tree = make_tree(
        **{
            f'{T}_res-1_desc-SPM_T1w.nii.gz': None,
            f'{T}_desc-SPM_T1w.json': '{"License": "LicenseRef-Lab"}',
            'docs/licenses/LicenseRef-Lab.txt': 'Terms of the lab\n',
        }
    )
    assert codes(tree) == set()


def test_listed_license_text_is_global():
    """SPDX-listed licenses whose text names no holder: the Archive holds the text."""
    tree = make_tree(
        **{
            f'{T}_res-1_desc-SPM_T1w.nii.gz': None,
            f'{T}_desc-SPM_T1w.json': '{"License": "CC-BY-SA-4.0"}',
        }
    )
    assert codes(tree) == set()
    tree = make_tree(**{'docs/licenses/CC-BY-SA-4.0.txt': 'Attribution-ShareAlike 4.0\n'})
    found = [i.message for i in validate_template(tree, mode='strict') if i.code == 'TF507']
    assert found == [
        'The Archive holds the text of CC-BY-SA-4.0: tf::docs/licenses/CC-BY-SA-4.0.txt.'
    ]


def test_tf_uris_well_formed():
    text = README + 'Atlas: `tf::docs/atlases/Smith2020.md`; tf:fsLR:README.md.\n'
    tree = make_tree(**{'README.md': text})
    assert codes(tree) == set()


def test_license_ref():
    tree = with_description(License='LicenseRef-MNI')
    tree = make_tree(
        **{
            'template_description.json': tree.read_text('template_description.json'),
            'LICENSE': 'SPDX-License-Identifier: LicenseRef-MNI\n\nCopyright (C) 1993-2009 ...\n',
        }
    )
    assert codes(tree) == set()


HEADER, ATLAS_ROW = (f'{line}\n' for line in ATLASES_TSV.splitlines())

ATLAS_CASES = [
    ({f'{T}_atlases.tsv': False}, 'TF601'),
    ({f'{T}_atlases.tsv': HEADER}, 'TF602'),
    (
        {f'{T}_atlases.tsv': HEADER + ATLAS_ROW + ATLAS_ROW.replace('Smith2020', 'Jones2021')},
        'TF603',
    ),
    (
        {
            f'{T}_atlases.tsv': 'name\tatlas_id\tlicense\n'
            + 'The Smith atlas\tatlas-Smith2020\tCC0-1.0\n'
        },
        'TF604',
    ),
    ({f'{T}_atlases.tsv': HEADER + ATLAS_ROW.replace('atlas-Smith2020', 'Smith2020')}, 'TF604'),
    ({f'{T}_atlases.tsv': HEADER + ATLAS_ROW.replace('["Smith J"]', 'Smith J')}, 'TF604'),
    ({f'{T}_atlases.tsv': HEADER + ATLAS_ROW.replace('\t20\t', '\ttwenty\t')}, 'TF604'),
    ({f'{T}_atlases.tsv': HEADER + ATLAS_ROW.replace('["Smith J"]', '["John Smith"]')}, 'TF310'),
    ({f'{T}_atlases.tsv': HEADER + ATLAS_ROW.replace('CC0-1.0', 'Public domain')}, 'TF605'),
    ({'docs/atlases/Smith2020.md': False}, 'TF606'),
    ({'atlas-Smith2020_description.json': '{"Name": "Old"}'}, 'TF607'),
    ({'atlas-Smith2020_description.json': False}, 'TF607'),
    ({f'{T}_atlas-Smith2020_dseg.json': '{"Authors": ["Smith J"]}'}, 'TF608'),
    ({'docs/atlases/Jones2021.md': '# The Jones atlas\n'}, 'TF609'),
    (
        {f'{T}_atlases.tsv': HEADER + ATLAS_ROW.replace('docs/atlases/Smith2020.md', 'n/a')},
        'TF609',
    ),
]


@pytest.mark.parametrize(('changes', 'code'), ATLAS_CASES)
def test_atlases(changes, code):
    assert code in codes(make_tree(**changes))


def test_atlas_license_needs_text_when_different():
    """An atlas under a LicenseRef license other than the template's: its text is required."""
    atlases = ATLASES_TSV.replace('CC0-1.0', 'LicenseRef-Lab')
    issues = validate_template(make_tree(**{f'{T}_atlases.tsv': atlases}), mode='strict')
    assert [i.path for i in issues if i.code == 'TF506'] == ['docs/licenses/LicenseRef-Lab.txt']


def test_license_header_matches():
    tree = make_tree(LICENSE=LICENSE.replace('CC-BY-4.0', 'CC-BY-4.0 '))
    assert codes(tree) == set()
