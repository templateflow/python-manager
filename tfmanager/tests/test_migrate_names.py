"""New names of the migration to TemplateFlow 2.0 (rules, res keys, guards, golden renames)."""

import hashlib
import json
import os
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from tfmanager.migrate.config import CONFIG_DIR, Config, ConfigError, Rename, load_config
from tfmanager.migrate.headers import Header, HeaderIndex
from tfmanager.migrate.names import (
    V2_ONLY,
    Conflict,
    Name,
    NamePlan,
    _guards,
    archive_table,
    plan_names,
    rows_of,
)
from tfmanager.migrate.renames import check_fragment, dump_fragment, merge_fragment
from tfmanager.migrate.res import plan_res, zoom_key
from tfmanager.migrate.snapshot import NA, Entry, Snapshot, load_v2_zip
from tfmanager.tree import MappingTree
from tfmanager.validate import validate_template
from tfmanager.validate.archive import renames_problems

T = 'tpl-Test'
GOLDEN = Path(__file__).parent / 'data' / 'renames-2.0.0.tsv'
GRID1 = {'zooms': [1.0, 1.0, 1.0], 'shape': [10, 10, 10], 'origin': [-5.0, -5.0, -5.0]}
GRID2 = {'zooms': [2.0, 2.0, 2.0], 'shape': [5, 5, 5], 'origin': [-5.0, -5.0, -5.0]}
CONFIG = Config(
    version='2.0.0',
    policies={'res_key': 'zoom'},
    atlas_labels=({'template': T, 'from': 'v3', 'to': 'Osen2019', 'evidence': 'A citation.'},),
)


def _md5(path: str) -> str:
    return hashlib.md5(path.encode()).hexdigest()


def header(path: str, grid: dict | None = None, name: str = T, **kwargs) -> Header:
    if path.endswith('.gii'):
        return Header(path=f'{name}/{path}', md5=_md5(path), format='gifti', shape=(4,), **kwargs)
    grid = grid or GRID1
    return Header(
        path=f'{name}/{path}',
        md5=_md5(path),
        format='nifti1',
        shape=tuple(grid['shape']),
        zooms=tuple(grid['zooms']),
        origin=tuple(grid['origin']),
        **kwargs,
    )


def snapshot(files, res: dict | None = None, rows=(), name: str = T) -> Snapshot:
    """A template of annexed files (md5 ``m``) and a description with ``res`` blocks."""
    description = {'Identifier': name.removeprefix('tpl-')}
    if res is not None:
        description['res'] = res
    text = json.dumps(description).encode()
    entries = {path: Entry(size=1, md5=_md5(path)) for path in files}
    entries['template_description.json'] = Entry(size=len(text), md5='d', content=text)
    return Snapshot(name, entries, tuple(rows))


def plan(files, grids=None, res=None, config=CONFIG, rows=(), headers=None):
    """Plan names; volumes are on GRID1 unless ``grids`` says otherwise (``None``: no facts)."""
    grids = grids or {}
    if headers is None:
        headers = {}
        for path in files:
            if path.endswith(('.nii.gz', '.gii')) and grids.get(path, True) is not None:
                h = header(path, grids.get(path))
                headers[h.path] = h
    snap = snapshot(files, {'1': GRID1} if res is None else res, rows)
    return plan_names(snap, config, HeaderIndex(headers))


RULE_CASES = [
    ('R01', f'{T}_atlas-v3_dseg.tsv', f'{T}_atlas-Osen2019_dseg.tsv'),
    ('R02', f'{T}_res-1_desc-DKT31_dseg.nii.gz', f'{T}_atlas-DKT31_res-1_dseg.nii.gz'),
    (
        'R03',
        f'{T}_atlas-Schaefer2018_desc-400Parcels7Networks_dseg.tsv',
        f'{T}_atlas-Schaefer2018_seg-7n_scale-400_dseg.tsv',
    ),
    (
        'R04',
        f'{T}_atlas-DiFuMo_desc-64dimensions_probseg.tsv',
        f'{T}_atlas-DiFuMo_scale-64_probseg.tsv',
    ),
    ('R05', f'{T}_atlas-CHARM_desc-level3_dseg.tsv', f'{T}_atlas-CHARM_scale-3_dseg.tsv'),
    ('R06', f'{T}_atlas-HOCPA_desc-th25_dseg.tsv', f'{T}_atlas-HOCPA_seg-th25_dseg.tsv'),
    ('R07', f'{T}_res-1_desc-CSF_probseg.nii.gz', f'{T}_res-1_label-CSF_probseg.nii.gz'),
    ('R08', f'{T}_res-1_label-SCGM_probseg.nii.gz', f'{T}_res-1_label-SGM_probseg.nii.gz'),
    ('R09', f'{T}_res-1_label-brain_mask.nii.gz', f'{T}_res-1_desc-brain_mask.nii.gz'),
    (
        'R10',
        f'{T}_atlas-A_stat-confidence_dseg.nii.gz',
        f'{T}_atlas-A_res-1_stat-confidence_statmap.nii.gz',
    ),
    ('R12', f'{T}_T1w.nii.gz', f'{T}_res-1_T1w.nii.gz'),
    ('R14', f'{T}_res-1_PET.nii.gz', f'{T}_res-1_pet.nii.gz'),
    ('R15', 'template_sample.tsv', f'{T}_participants.tsv'),
    ('R16', f'{T}_atlas-A_scale-01_dseg.tsv', f'{T}_atlas-A_scale-1_dseg.tsv'),
    (
        'R17',
        f'{T}_hemi-L_den-32k_desc-cortex_dparc.label.gii',
        f'{T}_hemi-L_den-32k_desc-cortex_mask.label.gii',
    ),
    (
        'R18',
        f'{T}_hemi-L_den-32k_myelinmap.func.gii',
        f'{T}_hemi-L_den-32k_myelinmap.shape.gii',
    ),
    ('R19', f'{T}_res-1_desc-eye_mask.nii.gz', f'{T}_res-2_desc-eye_mask.nii.gz'),
    ('R20', f'{T}_res-1_atlas-A_dseg.tsv', f'{T}_atlas-A_dseg.tsv'),
    ('R99', f'{T}_desc-a_res-1_T1w.nii.gz', f'{T}_res-1_desc-a_T1w.nii.gz'),
]


@pytest.mark.parametrize(('code', 'old', 'new'), RULE_CASES, ids=[c[0] for c in RULE_CASES])
def test_rule(code, old, new):
    files = [old]
    if code == 'R19':  # Off the grid of the other files of its key
        files.append(f'{T}_res-1_T1w.nii.gz')
    grids = {old: {**GRID1, 'shape': [5, 5, 5]}} if code == 'R19' else {}
    result = plan(files, grids=grids)
    assert result.renames == {old: new}
    assert code in result.rules[old]
    assert not result.findings


def test_rule_r13():
    old = f'{T}_atlas-CHARM_label-ACC_scale-3_desc-k3.label.gii'
    files = [old, f'{T}_atlas-CHARM_label-ACC_scale-1.label.gii']
    headers = {f'{T}/{p}': header(p, intent='NIFTI_INTENT_POINTSET', arrays=2) for p in files}
    result = plan(files, headers=headers)
    assert result.renames == {
        old: f'{T}_atlas-CHARM_scale-3_label-ACC_boundary.surf.gii',
        files[1]: f'{T}_atlas-CHARM_scale-1_label-ACC_boundary.surf.gii',
    }
    assert result.rules[old] == ('R13', 'R99')
    # A label GIFTI that is not a mesh is not renamed (M112)
    headers[f'{T}/{old}'] = header(old, intent='NIFTI_INTENT_LABEL', arrays=1)
    result = plan(files, headers=headers)
    assert old not in result.renames
    assert [(f.code, f.path) for f in result.findings if f.code == 'M112'] == [('M112', old)]


def test_rule_r10_extensions():
    """R10 renames the volume and its sidecar, not a table or a label GIFTI (no statmap)."""
    stem = f'{T}_atlas-A_stat-confidence'
    files = [f'{stem}_dseg.nii.gz', f'{stem}_dseg.json', f'{T}_atlas-B_stat-confidence_dseg.tsv']
    files.append(f'{T}_hemi-L_den-32k_atlas-B_stat-confidence_dseg.label.gii')
    result = plan(files)
    assert result.renames[files[0]] == f'{T}_atlas-A_res-1_stat-confidence_statmap.nii.gz'
    assert result.renames[files[1]] == f'{stem}_statmap.json'
    for path in files[2:]:
        assert 'R10' not in result.rules.get(path, ())
        assert not result.renames.get(path, path).endswith(('_statmap.tsv', '_statmap.label.gii'))
    assert not result.findings


@pytest.mark.parametrize(
    ('data', 'expected'),
    [
        # Codex review: the sidecar of a table keeps dseg with it
        (['atlas-A_stat-confidence_dseg.tsv'], 'dseg'),
        (['hemi-L_den-32k_atlas-A_stat-confidence_dseg.label.gii'], 'dseg'),
        # BIDS inheritance: a sidecar without seg applies to both volumes
        (
            [
                'atlas-A_seg-7n_stat-confidence_dseg.nii.gz',
                'atlas-A_seg-17n_stat-confidence_dseg.nii.gz',
            ],
            'statmap',
        ),
        (['cohort-1/tpl-Test_cohort-1_atlas-A_stat-confidence_dseg.nii.gz'], 'statmap'),
        # A sidecar that applies to no file follows its extension
        ([], 'statmap'),
        (['atlas-B_stat-confidence_dseg.tsv'], 'statmap'),
    ],
)
def test_rule_r10_sidecars(data, expected):
    """A sidecar with stat-<x> takes the suffix of the files it applies to."""
    sidecar = f'{T}_atlas-A_stat-confidence_dseg.json'
    files = [sidecar] + [path if '/' in path else f'{T}_{path}' for path in data]
    result = plan(files)
    assert not result.findings
    assert result.renames.get(sidecar, sidecar) == f'{T}_atlas-A_stat-confidence_{expected}.json'


def test_rule_r10_mixed_sidecar():
    """M114: a sidecar that applies to a volume (statmap) and to a table (dseg) blocks."""
    stem = f'{T}_atlas-A_stat-confidence'
    files = [f'{stem}_dseg.nii.gz', f'{stem}_dseg.json', f'{stem}_dseg.tsv']
    result = plan(files)
    assert [(f.code, f.path) for f in result.findings] == [('M114', files[1])]
    assert result.blocked
    assert result.renames[files[0]] == f'{T}_atlas-A_res-1_stat-confidence_statmap.nii.gz'


def test_rules_leave_new_names():
    """Masks keep desc (R07 aside); names of TemplateFlow 2.0 match no rule."""
    files = [
        f'{T}_res-1_desc-CSF_mask.nii.gz',
        f'{T}_res-1_label-CSF_probseg.nii.gz',
        f'{T}_atlas-Schaefer2018_seg-7n_scale-400_dseg.tsv',
        f'{T}_hemi-L_den-32k_desc-vaavg_midthickness.shape.gii',
        f'{T}_participants.tsv',
    ]
    result = plan(files)
    assert result.renames == {}
    assert not result.findings


def test_name():
    n = Name.of('cohort-1/tpl-Test_cohort-1_desc-a_res-1_T1w.nii.gz')
    assert n.raw() == 'cohort-1/tpl-Test_cohort-1_desc-a_res-1_T1w.nii.gz'
    assert n.path() == 'cohort-1/tpl-Test_cohort-1_res-1_desc-a_T1w.nii.gz'
    assert n.set('desc', None).raw() == 'cohort-1/tpl-Test_cohort-1_res-1_T1w.nii.gz'
    assert n.set('desc', 'b').get('desc') == 'b'
    assert n.move('desc', 'label').raw() == 'cohort-1/tpl-Test_cohort-1_res-1_label-a_T1w.nii.gz'
    with pytest.raises(Conflict):
        n.move('desc', 'res')
    assert Name.of('template_sample.tsv') is None


def test_entity_already_set():
    old = f'{T}_atlas-X_desc-DKT31_dseg.tsv'
    result = plan([old])
    assert [(f.code, f.path) for f in result.findings] == [('M102', old)]
    assert result.blocked


def test_decisions():
    config = replace(
        CONFIG,
        renames=(
            Rename(
                'label',
                T,
                {'suffix': 'label', 'extension': '.gii'},
                2,
                'why',
                set={'suffix': 'dseg', 'extension': '.label.gii'},
            ),
            Rename(
                'stack',
                T,
                {'atlas': ['A', 'B'], 'desc': None, 'scale': None},
                2,
                'why',
                remove=True,
            ),
            Rename(
                'tissue',
                T,
                {'atlas': 'W', 'desc': 'Tissue'},
                1,
                'why',
                set={'atlas': None, 'desc': 'tissues'},
            ),
        ),
    )
    files = [
        f'{T}_hemi-L_den-32k_label.gii',
        f'{T}_hemi-R_den-32k_label.gii',
        f'{T}_atlas-A_dseg.tsv',
        f'{T}_atlas-B_dseg.tsv',
        f'{T}_atlas-B_desc-level1_dseg.tsv',
        f'{T}_res-1_atlas-W_desc-Tissue_dseg.nii.gz',
    ]
    result = plan(files, config=config)
    assert result.renames == {
        files[0]: f'{T}_hemi-L_den-32k_dseg.label.gii',
        files[1]: f'{T}_hemi-R_den-32k_dseg.label.gii',
        files[4]: f'{T}_atlas-B_scale-1_dseg.tsv',
        files[5]: f'{T}_res-1_desc-tissues_dseg.nii.gz',
    }
    assert result.removed == {files[2]: 'stack', files[3]: 'stack'}
    assert result.rules[files[5]] == ('tissue',)
    assert rows_of(result)[files[2]] == NA
    assert not result.findings
    # A decision that matches more or fewer files than it says is stale (M108)
    config = replace(config, renames=config.renames[:2] + (replace(config.renames[2], count=3),))
    result = plan(files, config=config)
    assert [(f.code, f.path) for f in result.findings] == [('M108', 'renames/tissue')]
    # A decision that also matches a name it gives would apply again (M113)
    loose = Rename('loose', T, {'atlas': 'B', 'desc': None}, 1, 'why', remove=True)
    result = plan(files, config=replace(CONFIG, renames=(loose,)))
    assert [(f.code, f.path) for f in result.findings if f.code != 'M101'] == [
        ('M113', 'renames/loose')
    ]


def test_path_decision():
    """A decision with a path removes that file, whether it has a BIDS name or not."""
    files = ['template_sample.tsv', f'{T}_atlas-A_dseg.tsv']
    gone = Rename('sample', T, {}, 1, 'why', remove=True, path='template_sample.tsv')
    result = plan(files, config=replace(CONFIG, renames=(gone,)))
    assert result.removed == {'template_sample.tsv': 'sample'}
    assert rows_of(result)['template_sample.tsv'] == NA
    assert not result.findings
    assert plan(files).renames['template_sample.tsv'] == f'{T}_participants.tsv'  # R15
    # It matches no entities; once its file is gone, it is stale (M108)
    assert not gone.matches({'atlas': 'A'}, 'dseg', '.tsv')
    result = plan(files[1:], config=replace(CONFIG, renames=(gone,)))
    assert [(f.code, f.path) for f in result.findings] == [('M108', 'renames/sample')]


def test_uncovered():
    """Names that break the naming rules come with a decision to fill in (M101)."""
    files = [f'{T}_hemi-L_den-32k_roi.shape.gii', f'{T}_hemi-R_den-32k_roi.shape.gii']
    result = plan(files)
    assert {(f.code, f.path) for f in result.findings} == {('M101', p) for p in files}
    proposal = yaml.safe_load(result.findings[0].proposal)[0]
    assert proposal['match'] == {'suffix': 'roi', 'extension': '.shape.gii'}
    assert proposal['count'] == 2


def test_one_class_probseg():
    """R21 reads the volumes from the header facts: a 4D probseg keeps its desc."""
    one, four = f'{T}_res-1_desc-brain_probseg.nii.gz', f'{T}_res-1_desc-tissues_probseg.nii.gz'
    headers = {f'{T}/{one}': header(one), f'{T}/{four}': header(four)}
    headers[f'{T}/{four}'] = replace(headers[f'{T}/{four}'], shape=(*GRID1['shape'], 3))
    result = plan([one, four], headers=headers)
    assert result.renames == {one: f'{T}_res-1_label-brain_probseg.nii.gz'}
    assert result.rules[one] == ('R21',)
    del headers[f'{T}/{one}']
    assert 'M110' in [f.code for f in plan([one], headers=headers).findings]


def test_merge_copies():
    """A rename onto a file with the same bytes merges into it (R22)."""
    old, keep = f'{T}_res-01_desc-brain_probseg.nii.gz', f'{T}_res-01_label-brain_probseg.nii.gz'
    snap = snapshot([old, keep], {'01': GRID1})
    snap = replace(snap, entries={**snap.entries, old: snap.entries[keep]})
    md5 = snap.entries[keep].md5
    headers = HeaderIndex({f'{T}/{p}': replace(header(p), md5=md5) for p in (old, keep)})
    result = plan_names(snap, CONFIG, headers)
    new = f'{T}_res-1_label-brain_probseg.nii.gz'
    assert result.renames == {old: new, keep: new}
    assert result.merged == {old}
    assert result.rules == {old: ('R16', 'R21', 'R22'), keep: ('R16',)}
    assert old not in result.new_paths(snap.entries)
    assert rows_of(result) == {old: new, keep: new}
    assert not result.findings


def test_guards():
    # Two files take the same name (M103), or names that differ in case only (M104)
    files = [f'{T}_res-1_desc-CSF_probseg.nii.gz', f'{T}_res-1_label-CSF_probseg.nii.gz']
    assert [f.code for f in plan(files).findings] == ['M103']
    files = [f'{T}_res-1_desc-CSF_probseg.nii.gz', f'{T}_res-1_label-Csf_probseg.nii.gz']
    # (the naming checks also see the clash: M101 on both)
    assert sorted(f.code for f in plan(files).findings) == ['M101', 'M101', 'M104']
    # A new name that is an old name of the renames table (M105)
    old = f'{T}_res-1_desc-CSF_probseg.nii.gz'
    rows = [(f'{T}_res-1_label-CSF_probseg.nii.gz', f'{T}_res-1_T1w.nii.gz')]
    result = plan([old, f'{T}_res-1_T1w.nii.gz'], rows=rows)
    assert [(f.code, f.path) for f in result.findings] == [('M105', old)]
    # Into a path the legacy skeleton leaves out (M106), or another directory (M107)
    snap = snapshot(['a.json', 'cohort-1/b.json'])
    moved = NamePlan(
        T, renames={'a.json': 'atlas-A_description.json', 'cohort-1/b.json': 'b.json'}
    )
    assert [(f.code, f.path) for f in _guards(snap, moved)] == [
        ('M106', 'a.json'),
        ('M107', 'cohort-1/b.json'),
    ]


def test_v2_only():
    """The paths ``build-skeletons.py`` leaves out of the legacy skeleton."""
    for path in (
        'docs/atlases/A.md',
        f'{T}_atlases.tsv',
        f'{T}_cohorts.tsv',
        'atlas-A_description.json',
    ):
        assert any(r.match(path) for r in V2_ONLY), path
    for path in (f'{T}_atlas-A_dseg.json', f'{T}_participants.tsv', f'{T}_res-1_T1w.json'):
        assert not any(r.match(path) for r in V2_ONLY), path


def _res(files, grids, res, assign=None, skip=()):
    headers = {}
    for path in files:
        h = header(path, grids.get(path, GRID1))
        headers[h.path] = h
    return plan_res(snapshot(files, res), HeaderIndex(headers), assign, skip=skip)


def test_res_keys():
    """Described keys lose their zero padding (R16); other keys follow the zoom policy (R11)."""
    files = [f'{T}_res-01_T1w.nii.gz', f'{T}_res-iso4mm_T1w.nii.gz']
    grid4 = {'zooms': [4.0] * 3, 'shape': [3, 3, 3], 'origin': [-5.0] * 3}
    result = _res(files, {files[1]: grid4}, {'01': GRID1, 'iso4mm': grid4})
    assert result.keymap == {'01': '1', 'iso4mm': '4'}
    assert result.keys == {files[0]: '1', files[1]: '4'}
    assert result.rules == {files[0]: 'R16', files[1]: 'R11'}
    assert {k: b.status for k, b in result.blocks.items()} == {'1': 'kept', '4': 'kept'}


def test_res_blocks():
    files = [f'{T}_res-1_T1w.nii.gz', f'{T}_res-1_T2w.nii.gz', f'{T}_res-2_T1w.nii.gz']
    # A block that no file matches is rebuilt from its files
    wrong = {**GRID1, 'shape': [9, 9, 9]}
    result = _res(files, {files[2]: GRID2}, {'1': wrong, '2': GRID2})
    assert result.blocks['1'].status == 'rebuilt'
    assert result.blocks['1'].grids[None].shape == (10, 10, 10)
    assert result.rules == {}
    # Files without a block get one; files without res take the key of their grid (R12)
    files += [f'{T}_PDw.nii.gz']
    result = _res(files, {files[2]: GRID2, files[3]: GRID2}, None)
    assert {k: b.status for k, b in result.blocks.items()} == {'1': 'new', '2': 'new'}
    assert (result.keys[files[3]], result.rules[files[3]]) == ('2', 'R12')
    # No grid shared by most of the files of a key (M109)
    result = _res(files[:2], {files[1]: GRID2}, {'1': wrong})
    assert [f.code for f in result.findings] == ['M109', 'M109']


def test_res_off_grid():
    """Files off their block take a new key (R19): the voxel size when free, else an index."""
    files = [
        f'{T}_res-1_T1w.nii.gz',
        f'{T}_res-1_desc-eye_mask.nii.gz',
        f'{T}_res-1_desc-face_mask.nii.gz',
        f'{T}_res-2_desc-head_mask.nii.gz',
        f'{T}_res-2_T1w.nii.gz',
    ]
    grid4 = {'zooms': [4.0] * 3, 'shape': [3, 3, 3], 'origin': [-5.0] * 3}
    shifted = {**GRID2, 'origin': [-4.0, -4.0, -4.0]}
    grids = {
        files[1]: {**GRID1, 'shape': [5, 5, 5]},
        files[2]: grid4,
        files[3]: shifted,
        files[4]: GRID2,
    }
    result = _res(files, grids, {'1': GRID1, '2': GRID2})
    # The 4 mm grid takes res-4 before the 2 mm one takes an index
    assert {p: result.keys[p] for p in files[1:4]} == dict(zip(files[1:4], '345', strict=True))
    assert {result.rules[p] for p in files[1:4]} == {'R19'}
    assert {k: b.status for k, b in result.blocks.items()} == {
        '1': 'kept',
        '2': 'kept',
        '3': 'new',
        '4': 'new',
        '5': 'new',
    }
    # Unless the config says otherwise
    result = _res(files, grids, {'1': GRID1, '2': GRID2}, assign={files[1]: '1'})
    assert (result.keys[files[1]], result.rules[files[1]]) == ('1', 'res_assign')
    result = _res(files, grids, {'1': GRID1, '2': GRID2}, assign={'missing.nii.gz': '1'})
    assert [f.code for f in result.findings] == ['M108']


def test_res_cohorts():
    """Cohorts whose grids differ only in their origin share a key."""
    files = [f'cohort-{c}/{T}_cohort-{c}_T1w.nii.gz' for c in (1, 2)]
    small = {'zooms': [0.2] * 3, 'shape': [8, 8, 8], 'origin': [0.0] * 3}
    grids = {files[1]: {**small, 'origin': [1.0, 0.0, 0.0]}, files[0]: small}
    result = _res(files, grids, None)
    assert {result.keys[p] for p in files} == {'1'}
    assert set(result.blocks['1'].grids) == {'1', '2'}
    # Also when some cohorts name their key and another cohort has no file with it
    files += [f'cohort-1/{T}_cohort-1_res-1_T1map.nii.gz']
    grids[files[2]] = small
    result = _res(files, grids, None)
    assert {result.keys[p] for p in files} == {'1'}
    assert result.rules[files[1]] == 'R12'
    assert result.blocks['1'].grids['2'].origin == (1.0, 0.0, 0.0)
    # Unless the grid differs in more than its origin
    grids[files[1]] = {**small, 'shape': [9, 9, 9]}
    result = _res(files, grids, None)
    assert result.keys[files[1]] != '1'


def test_res_facts():
    files = [f'{T}_T1w.nii.gz', f'{T}_T2w.nii.gz']
    h = header(files[1])
    headers = HeaderIndex({h.path: replace(h, md5='other')})
    result = plan_res(snapshot(files, {'1': GRID1}), headers)
    assert sorted((f.code, f.path) for f in result.findings) == [
        ('M110', files[0]),
        ('M111', files[1]),
    ]


def test_res_skip():
    """A file that a decision removes makes no block, even off its grid."""
    files = [f'{T}_res-1_T1w.nii.gz', f'{T}_res-1_desc-head_mask.nii.gz']
    big = {**GRID1, 'shape': [20, 20, 20]}
    result = _res(files, {files[1]: big}, {'1': GRID1})
    assert sorted(result.blocks) == ['1', '2']
    result = _res(files, {files[1]: big}, {'1': GRID1}, skip={files[1]})
    assert sorted(result.blocks) == ['1']
    assert files[1] not in result.keys


def test_res_skip_frees_key():
    """A key that only removed files name is not reserved: a new grid can take it."""
    files = [f'{T}_res-1_T1w.nii.gz', f'{T}_res-2_desc-head_mask.nii.gz', f'{T}_desc-x_T1w.nii.gz']
    grids = {files[1]: {**GRID2, 'shape': [7, 7, 7]}, files[2]: GRID2}
    result = _res(files, grids, {'1': GRID1})
    assert result.keys[files[2]] == '3'
    result = _res(files, grids, {'1': GRID1}, skip={files[1]})
    assert result.keymap == {'1': '1'}
    assert result.keys[files[2]] == '2'


def test_zoom_key():
    assert zoom_key((2.0, 2.0, 2.0), set()) == '2'
    assert zoom_key((0.25,) * 3, {'1', '2'}) == '3'


def test_config():
    config = load_config()
    assert config.atlas_label('tpl-WHS', 'v3') == 'Osen2019'
    assert config.assigned('tpl-Fischer344') == {
        'tpl-Fischer344_hemi-L_desc-brain_mask.nii.gz': '1',
        'tpl-Fischer344_hemi-R_desc-brain_mask.nii.gz': '1',
    }
    assert len(config.digest) == 64


@pytest.mark.parametrize(
    ('change', 'message'),
    [
        (lambda d: d['renames'][0].pop('why'), "'why' is a required property"),
        (lambda d: d['renames'][0]['set'].update(desc='a_b'), 'desc-a_b is not valid'),
        (lambda d: d['renames'][0]['match'].update(foo='a'), "unknown entity 'foo'"),
        (lambda d: d['renames'][0]['set'].update(suffix='roi'), "unknown suffix 'roi'"),
        (lambda d: d['renames'][0]['set'].update(suffix=None), "None is not of type 'string'"),
        (lambda d: d['renames'][0]['set'].update(extension=None), "None is not of type 'string'"),
        (lambda d: d['renames'][0]['set'].update(extension='.roi.gii'), 'unknown extension'),
        (lambda d: d['renames'].append(dict(d['renames'][0])), 'is used twice'),
        (lambda d: d['renames'][0].pop('match'), 'is not valid under any of the given schemas'),
        (
            lambda d: d['renames'].append(
                {
                    'id': 'p',
                    'template': 'tpl-NKI',
                    'path': 'a.tsv',
                    'set': {'desc': 'b'},
                    'count': 1,
                    'why': 'A reason to test.',
                }
            ),
            'a path decision removes its file',
        ),
        (lambda d: d['atlas_labels'][0].update(to='v5'), 'is not an atlas name'),
        (
            lambda d: d['atlas_labels'].append(
                {**d['atlas_labels'][0], 'from': 'Osen2019', 'to': 'Osen2020'}
            ),
            'renamed again',
        ),
    ],
)
def test_config_errors(tmp_path, change, message):
    data = yaml.safe_load(CONFIG_DIR.joinpath('2.0.0.yaml').read_text())
    change(data)
    path = tmp_path / 'config.yaml'
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ConfigError, match=message):
        load_config(path)


def test_merge_fragment():
    rows = merge_fragment([('a', 'b'), ('c', 'n/a'), ('d', 'purge')], {'b': 'B', 'e': 'n/a'})
    assert rows == [('a', 'B'), ('b', 'B'), ('c', 'n/a'), ('d', 'purge'), ('e', 'n/a')]
    with pytest.raises(ValueError, match='already an old name'):
        merge_fragment([('a', 'b')], {'a': 'c'})
    # Sorted by bytes, as LC_ALL=C sort
    assert [r[0] for r in merge_fragment([], {'b': 'x', 'B': 'x', 'a': 'x'})] == ['B', 'a', 'b']


def test_check_fragment():
    files = ['b', 'c']
    assert check_fragment(dump_fragment([('a', 'b'), ('x', 'n/a'), ('y', 'purge')]), files) == []
    assert check_fragment('old\tnew\n', files) == ["1: the header must be 'old_path<TAB>new_path'"]
    text = dump_fragment(
        [('../a', 'b'), ('d', 'c'), ('d', 'b'), ('b', 'c'), ('e', 'f'), ('g', '')]
    )
    assert check_fragment(text, files) == [
        "2: invalid old_path '../a'",
        "4: 'd' is listed twice",
        "5: 'b' is still in the template",
        "6: 'f' is not a file of the template",
        '7: expected two tab-separated columns',
    ]


# The Archive before TemplateFlow 2.0 (the pinned v2 skeleton)


@pytest.fixture(scope='module')
def archive(skeleton_v2):
    snapshots = load_v2_zip(skeleton_v2)
    config, headers = load_config(), HeaderIndex.bundled()
    return snapshots, {name: plan_names(s, config, headers) for name, s in snapshots.items()}


def test_golden(archive):
    """The renames of the Archive, reviewed (set ``TFMGR_UPDATE_GOLDEN=1`` to write them)."""
    table = archive_table(archive[1])
    if os.getenv('TFMGR_UPDATE_GOLDEN'):
        GOLDEN.write_text(table)
    assert table == GOLDEN.read_text()


def test_archive_rules(archive):
    _, plans = archive
    assert not [f for p in plans.values() for f in p.findings]
    fired = Counter(r for p in plans.values() for rules in p.rules.values() for r in rules)
    # fmt: off
    assert fired == {
        'R01': 6, 'R02': 1, 'R03': 96, 'R04': 15, 'R05': 36, 'R06': 36, 'R07': 15,
        'R08': 3, 'R09': 6, 'R10': 2, 'R11': 1, 'R12': 158, 'R13': 831, 'R14': 1,
        'R15': 1, 'R16': 238, 'R17': 12, 'R18': 18, 'R19': 28, 'R20': 8, 'R21': 2, 'R22': 1,
        'R99': 1258, 'empty-HOSPA-probseg': 1,
        'res_assign': 2, 'NMT31Sym-stacks': 6, 'SUIT-curv': 1, 'VALiDATe29-T2starw': 1,
        'WHS-T2starw': 2, 'dhcpAsym-cortex': 18,
        'dhcpAsym-parcellation': 18, 'MouseIn-seg-v1': 1, 'drop-desc-avgseg': 3,
        'drop-desc-fMRIPrep': 1, 'drop-desc-reg': 2, 'tissues-Fischer344': 1,
        'tissues-NKI': 2, 'tissues-NMT31Sym': 2, 'tissues-RESILIENT': 4, 'tissues-WHS': 1,
        'tissues4-OASIS30ANTs': 2, 'tissues6-OASIS30ANTs': 2,
        'NKI-sample': 1, 'UNCInfant-neonate-T2w': 3, 'UNCInfant-cerebrum-probseg': 3,
        'WHS-v2brain': 2, 'WHS-Osen2019-brain': 2,
        '6Asym-from-2009cAsym': 2, '6Asym-DiFuMo': 10, '6Asym-dilated-brain-mask': 1,
        '2009cAsym-from-OASISTRT20': 1,
        '2009cAsym-head-masks': 2, 'fsaverage-aparc-table': 1, 'fsaverage-fsaverage6-T1w': 1,
    }
    # fmt: on


def test_codes_documented():
    """Every rule of the golden table and every finding of the sources has a summary."""
    import re

    from tfmanager.migrate import names, res
    from tfmanager.migrate.findings import CODES

    documented = {code for code, _, _ in names.RULES} | set(res.RULES) | set(names.OTHER_RULES)
    decisions = {r.id for r in load_config().renames} | {'res_assign'}
    for line in GOLDEN.read_text().splitlines()[1:]:
        for code in line.split('\t')[2].split():
            assert code in documented | decisions, line
    package = Path(names.__file__).parent
    used = set()
    for path in package.glob('*.py'):
        used |= set(re.findall(r"'(M[0-9]{3})'", path.read_text()))
    assert used <= set(CODES), sorted(used - set(CODES))


def test_archive_properties(archive):
    """Unique names (also ignoring case), in their directory, valid, and never v2-only."""
    snapshots, plans = archive
    for name, plan in plans.items():
        result = plan.new_paths(snapshots[name].entries)
        assert len(set(result.values())) == len(result), name
        assert len({p.lower() for p in result.values()}) == len(result), name
        for old, new in plan.renames.items():
            assert new.rpartition('/')[0] == old.rpartition('/')[0]
            assert not any(r.match(new) for r in V2_ONLY)
        tree = MappingTree(
            name, {n: snapshots[name].entries[o].content for o, n in result.items()}
        )
        issues = validate_template(tree, mode='strict', level='names')
        assert not [i for i in issues if i.severity == 'error'], name


def test_archive_fragments(archive):
    """The template action accepts every new .renames.tsv, and TF804 the root table."""
    snapshots, plans = archive
    root, current = [], set()
    for name, plan in plans.items():
        result = plan.new_paths(snapshots[name].entries)
        rows = merge_fragment(snapshots[name].rows, rows_of(plan))
        assert check_fragment(dump_fragment(rows), result.values()) == [], name
        current |= {f'{name}/{p}' for p in result.values()}
        root += [(f'{name}/{o}', n if n in (NA, 'purge') else f'{name}/{n}') for o, n in rows]
    text = 'old_path\tnew_path\n' + ''.join(f'{o}\t{n}\n' for o, n in sorted(root))
    assert renames_problems(text, current.__contains__) == []


def test_archive_idempotent(archive):
    """Planning the migrated Archive renames nothing (its decisions no longer match: M108).

    Keys pinned by ``res_assign`` follow their files, as the config would after the migration
    (those files are off their grid until their data fix).
    """
    snapshots, plans = archive
    config, bundled = load_config(), HeaderIndex.bundled()
    for name, plan in plans.items():
        snap = snapshots[name]
        result = plan.new_paths(snap.entries)
        assigned = {
            f'{name}/{result[path]}': {'res': key, 'why': 'Follows its file.'}
            for path, key in config.assigned(name).items()
        }
        headers = {}
        for old, new in result.items():
            h, _ = bundled.get(f'{name}/{old}', snap.entries[old].md5)
            if h is not None:
                headers[f'{name}/{new}'] = replace(h, path=f'{name}/{new}')
        migrated = Snapshot(
            name,
            {new: snap.entries[old] for old, new in result.items()},
            tuple(merge_fragment(snap.rows, rows_of(plan))),
        )
        moved = replace(config, res_assign=assigned)
        again = plan_names(migrated, moved, HeaderIndex(headers))
        assert (again.renames, again.removed) == ({}, {}), name
        assert {f.code for f in again.findings} <= {'M108'}, name
