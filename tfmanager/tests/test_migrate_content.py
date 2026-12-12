"""Content of the migration to TemplateFlow 2.0 (transforms, rows, flip, golden res blocks)."""

import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from tfmanager.migrate.config import CONFIG_DIR, Config, ConfigError, Edit, License, load_config
from tfmanager.migrate.content import TRANSFORMS, changes_entry, description, plan_content
from tfmanager.migrate.engine import plan_template, res_table
from tfmanager.migrate.findings import CODES
from tfmanager.migrate.headers import Header, HeaderIndex
from tfmanager.migrate.labels import LabelIndex
from tfmanager.migrate.legacy import check_gate, load_legacy_zip, previous_names
from tfmanager.migrate.names import plan_names
from tfmanager.migrate.renames import check_fragment, dump_fragment
from tfmanager.migrate.res import ResPlan
from tfmanager.migrate.snapshot import NA, Entry, Snapshot, load_v2_zip
from tfmanager.ruleset import load_ruleset

T = 'tpl-Test'
DATE = '2027-01-15'
GOLDEN = Path(__file__).parent / 'data' / 'res-2.0.0.tsv'
TRANSFORM = re.compile(r'^T[0-9]{2}$')
GRID1 = {'zooms': [1.0, 1.0, 1.0], 'shape': [10, 10, 10], 'origin': [-5.0, -5.0, -5.0]}
GRID2 = {'zooms': [2.0, 2.0, 2.0], 'shape': [5, 5, 5], 'origin': [-5.0, -5.0, -5.0]}
GITATTRIBUTES = '* annex.backend=MD5E\n'
CONFIG = Config(
    version='2.0.0',
    policies={'res_key': 'zoom', 'content_change': 'freeze', 'flip': 'when-clean'},
    gitattributes=GITATTRIBUTES,
    licenses=(
        License(
            id='Test',
            template='tpl-Test',
            license='CC0-1.0',
            basis='upstream',
            url='https://example.org/test',
            why='The license of the test template.',
            retrieved='2027-01-01',
            quote='No rights reserved.',
            license_file='keep',
        ),
    ),
)
DESC = {
    'Identifier': 'Test',
    'Name': 'A test template',
    'Authors': ['Doe J'],
    'License': 'CC0-1.0',
    'Species': 'Homo sapiens',
    'ReferencesAndLinks': ['https://doi.org/10.1/x'],
    'BIDSVersion': '1.1.0',
    'TemplateFlowVersion': '1.0.0',
    'res': {'01': GRID1},
}
README = ('The Test template, averaged from many brains. ' * 10).encode()
LICENSE = b'SPDX-License-Identifier: CC0-1.0\n\nNo rights reserved.\n'


def text(data) -> Entry:
    data = data if isinstance(data, bytes) else data.encode()
    return Entry(len(data), hashlib.md5(data).hexdigest(), data)


def annexed(path: str) -> Entry:
    return Entry(100, hashlib.md5(path.encode()).hexdigest())


def template(files: dict, desc: dict | None = None, rows=()) -> Snapshot:
    """A template: volumes (``None``) are annexed, other files are text."""
    entries = {path: annexed(path) if data is None else text(data) for path, data in files.items()}
    entries.setdefault('template_description.json', text(json.dumps(desc or DESC, indent=2)))
    entries.setdefault('LICENSE', text(LICENSE))
    return Snapshot(T, entries, tuple(rows))


def facts(snap: Snapshot, grids: dict | None = None) -> HeaderIndex:
    """Header facts of every volume (on GRID1 unless ``grids`` says otherwise)."""
    grids = grids or {}
    out = {}
    for path, entry in snap.entries.items():
        if path.endswith('.nii.gz'):
            grid = grids.get(path, GRID1)
            shape = tuple(grid['shape']) + tuple(grid.get('volumes', ()))
            out[f'{T}/{path}'] = Header(
                path=f'{T}/{path}',
                md5=entry.md5,
                format='nifti1',
                shape=shape,
                zooms=tuple(grid['zooms']),
                origin=tuple(grid['origin']),
            )
    return HeaderIndex(out)


def plan(snap, grids=None, config=CONFIG, **kwargs):
    return plan_template(snap, config, facts(snap, grids), date=DATE, **kwargs)


def written(p, path: str):
    return json.loads(p.content.files[path])


def test_references():
    """T05: bids:: URIs, file names, Resolution keys and cache paths follow the renames."""
    vol = f'{T}_res-01_T1w.nii.gz'
    sidecar = {
        'SpatialReference': f'bids::{T}/{vol}',
        'Resolution': {'01': f'On the grid of {vol}'},
        'Reference': f'/home/me/.cache/templateflow/{T}/{vol}',
        'Provenance': f'sub-01_{vol.removeprefix(T)}',
    }
    snap = template(
        {
            vol: None,
            f'{T}_res-01_dseg.nii.gz': None,
            f'{T}_res-01_dseg.json': json.dumps(sidecar),
            f'{T}_seg-x_dseg.json': json.dumps(sidecar),
        }
    )
    p = plan(snap)
    new = f'{T}_res-1_T1w.nii.gz'
    expected = {
        'SpatialReference': f'bids::{T}/{new}',
        'Resolution': {'1': f'On the grid of {new}'},
        'Reference': f'bids::{T}/{new}',
        'Provenance': sidecar['Provenance'],
    }
    assert written(p, f'{T}_res-1_dseg.json') == expected
    assert written(p, f'{T}_seg-x_dseg.json') == expected
    assert p.content.transforms[f'{T}_seg-x_dseg.json'] == ('T05',)
    # A renamed file whose bytes change keeps its old bytes at its old name (freeze)
    assert p.rows[f'{T}_res-01_dseg.json'] == NA
    assert p.rows[f'{T}_res-01_dseg.nii.gz'] == f'{T}_res-1_dseg.nii.gz'
    assert f'{T}_seg-x_dseg.json' not in p.rows


def test_edits():
    side = f'{T}_seg-x_dseg.json'
    snap = template({f'{T}_res-01_T1w.nii.gz': None, side: '{"A": 1, "B": 2}'})
    edits = (
        Edit('fix', T, side, 'A reason for it.', set={'C': 3}, remove=('A',)),
        Edit('gone', T, f'{T}_nothere.json', 'A reason for it.', set={'C': 3}),
    )
    p = plan(snap, config=replace(CONFIG, edits=edits))
    assert written(p, side) == {'B': 2, 'C': 3}
    assert p.content.transforms[side] == ('fix',)
    assert [(f.code, f.path) for f in p.findings if f.code == 'M108'] == [('M108', 'edits/gone')]


def test_edits_changes():
    """Every key of every effective edit of a file is listed, in config order, once."""
    side = f'{T}_seg-x_dseg.json'
    snap = template({f'{T}_res-01_T1w.nii.gz': None, side: '{"A": 1, "B": 2}'})
    edits = (
        Edit('one', T, side, 'A reason for it.', set={'C': 3}, remove=('A',)),
        Edit('same', T, side, 'Already so.', set={'B': 2}),
        Edit('two', T, side, 'A reason for it.', set={'D': 4, 'C': 5}),
    )
    p = plan(snap, config=replace(CONFIG, edits=edits), authored={'README.md': README})
    assert written(p, side) == {'B': 2, 'C': 5, 'D': 4}
    assert p.content.transforms[side] == ('one', 'two')
    changes = p.content.files['CHANGES'].decode()
    assert f'  - {side}: C, A, D corrected.' in changes


def test_description_res():
    """T06: blocks kept (values and all), rebuilt, new, matched (R12), and unused.

    A described key that no file uses goes, but is not given to a new grid (res-4).
    """
    kept = {'zooms': [1, 1, 1], 'shape': [10, 10, 10], 'origin': [-5, -5, -5]}
    desc = {
        **DESC,
        'res': {'01': kept, '02': {**GRID2, 'origin': [0.0, 0.0, 0.0]}, '03': GRID2},
        'zooms': [1, 1, 1],
    }
    files = {
        f'{T}_res-01_T1w.nii.gz': None,
        f'{T}_res-02_T1w.nii.gz': None,
        f'{T}_T2w.nii.gz': None,
        f'{T}_desc-x_mask.nii.gz': None,
    }
    grids = {
        f'{T}_res-02_T1w.nii.gz': GRID2,
        f'{T}_desc-x_mask.nii.gz': {**GRID1, 'shape': [12, 12, 12]},
    }
    p = plan(template(files, desc), grids)
    out = written(p, 'template_description.json')
    assert out['res'] == {
        '1': kept,
        '2': GRID2,
        '4': {**GRID1, 'shape': [12, 12, 12]},
    }
    assert 'zooms' not in out
    assert p.names.renames[f'{T}_T2w.nii.gz'] == f'{T}_res-1_T2w.nii.gz'
    assert p.names.renames[f'{T}_desc-x_mask.nii.gz'] == f'{T}_res-4_desc-x_mask.nii.gz'


def test_description_cohorts():
    """Cohorts with their own origin: the first cohort's grid, and overrides."""
    files = {f'cohort-{c}/{T}_cohort-{c}_T1w.nii.gz': None for c in (1, 2)}
    desc = {
        **DESC,
        'cohort': {
            '1': {'age': 3, 'units': 'yr', 'origin': [5, 5, 5]},
            '2': {'age': [4], 'units': 'weeks', 'gender': ['2M', '1F'], 'origin': [6, 6, 6]},
        },
    }
    desc.pop('res')
    other = {**GRID1, 'origin': [-6.0, -6.0, -6.0]}
    grids = {f'cohort-2/{T}_cohort-2_T1w.nii.gz': other}
    out = written(plan(template(files, desc), grids), 'template_description.json')
    assert out['res'] == {'1': GRID1}
    assert out['cohort'] == {
        '1': {'age': [3, 3], 'units': 'years'},
        '2': {
            'age': [4, 4],
            'units': 'weeks',
            'sex': '2M/1F',
            'res': {'1': {'origin': [-6.0, -6.0, -6.0]}},
        },
    }


def test_description_fields():
    desc = {
        'RRID': 'SCR_1',
        'Funding': {'NIH': ['R1', 'R2'], 'NSF': 'S3'},
        'ReferencesAndLinks': ['doi:10.1000/x', 'https://example.org'],
    }
    assert description(desc, ResPlan()) == {
        'RRID': 'RRID:SCR_1',
        'Funding': ['NIH R1', 'NIH R2', 'NSF S3'],
        'ReferencesAndLinks': ['https://doi.org/10.1000/x', 'https://example.org'],
    }
    done = {'RRID': 'RRID:SCR_1', 'Funding': ['NIH R1']}
    assert description(done, ResPlan()) == done


def test_generated_and_hidden():
    """T08 writes the cohorts table, deletes a stale one (n/a); T09 the .gitattributes."""
    stale = template({f'{T}_res-01_T1w.nii.gz': None, f'{T}_cohorts.tsv': 'cohort_id\n'})
    p = plan(stale)
    assert p.content.deleted == {f'{T}_cohorts.tsv'}
    assert p.rows[f'{T}_cohorts.tsv'] == NA
    assert p.content.hidden == {'.gitattributes': GITATTRIBUTES.encode()}
    files = {f'cohort-1/{T}_cohort-1_res-01_T1w.nii.gz': None}
    desc = {**DESC, 'cohort': {'1': {'age': [1, 2], 'units': 'years'}}}
    p = plan(template(files, desc))
    assert p.content.transforms[f'{T}_cohorts.tsv'] == ('T08',)
    assert p.content.files[f'{T}_cohorts.tsv'].startswith(b'cohort_id\t')


def test_flip():
    """Clean: versions change and CHANGES gets its entry. Otherwise M205, and neither."""
    files = {f'{T}_res-01_T1w.nii.gz': None, 'CHANGES': '1.0.0 2018-12-15\n\n  - Initial\n'}
    snap = template(files)
    p = plan(snap, authored={'README.md': README})
    assert p.content.flip and not p.findings
    out = written(p, 'template_description.json')
    assert (out['BIDSVersion'], out['TemplateFlowVersion']) == ('1.11.0', '2.0.0')
    changes = p.content.files['CHANGES'].decode()
    assert changes.startswith(f'2.0.0 {DATE}\n  - File names follow')
    assert 'New files: README.md.' in changes
    assert changes.endswith('\n\n1.0.0 2018-12-15\n\n  - Initial\n')
    assert p.content.transforms == {
        'template_description.json': ('T06',),
        'README.md': ('T10',),
        'CHANGES': ('T11',),
    }
    p = plan(snap)
    assert not p.content.flip
    assert [f.code for f in p.findings] == ['M201', 'M205']
    out = written(p, 'template_description.json')
    assert (out['BIDSVersion'], out['TemplateFlowVersion']) == ('1.1.0', '1.0.0')
    assert 'CHANGES' not in p.content.writes
    assert 'TF340' in {i.code for i in p.content.after}


def test_rewritten():
    """A file written by hand over one of the template is listed as rewritten, not new."""
    files = {f'{T}_res-01_T1w.nii.gz': None, 'README.md': '# Old\n'}
    p = plan(template(files), authored={'README.md': README})
    changes = p.content.files['CHANGES'].decode()
    assert '  - Rewritten: README.md.' in changes and 'New files' not in changes
    p = plan(template({**files, 'README.md': README.decode()}), authored={'README.md': README})
    assert 'README.md' not in p.content.writes
    assert 'Rewritten' not in p.content.files['CHANGES'].decode()


def test_authored_and_date():
    snap = template({f'{T}_res-01_T1w.nii.gz': None})
    with pytest.raises(ValueError, match='annexed'):
        plan(snap, authored={f'{T}_res-1_T1w.nii.gz': b'x'})
    with pytest.raises(ValueError, match='not a date'):
        plan_template(snap, CONFIG, facts(snap), date='January')


def test_changes_entry():
    entry = changes_entry(
        '2.0.0',
        DATE,
        load_ruleset(),
        renamed=1,
        removed=2,
        fields=['RRID', 'sex', 'Name'],
        references=['a.json', 'b.json'],
        edited={'a.json': ['Source']},
        created=[],
    )
    assert entry.splitlines() == [
        f'2.0.0 {DATE}',
        '  - File names follow TemplateFlow 2.0 (BIDS 1.11.0): 1 file renamed and 2 removed.',
        '    .renames.tsv lists the former names, which the TemplateFlow client serves, with a',
        '    warning, until its version 27.0.',
        '  - template_description.json: RRID with its prefix; cohort sex (was gender); Name',
        '    updated.',
        '  - References to renamed files follow the new names in 2 JSON files.',
        '  - a.json: Source corrected.',
    ]


def test_fingerprints():
    """Plans are deterministic, and the result's fingerprint sees content and rows."""
    snap = template({f'{T}_res-01_T1w.nii.gz': None})
    a, b = plan(snap), plan(snap)
    assert (a.base, a.result) == (b.base, b.result) == (snap.fingerprint(), a.result)
    assert a.result != a.base
    entries = a.entries(snap)
    assert entries[f'{T}_res-1_T1w.nii.gz'] == snap.entries[f'{T}_res-01_T1w.nii.gz']
    migrated = Snapshot(T, entries, tuple(a.fragment))
    assert migrated.fingerprint() == a.result


@pytest.mark.parametrize(
    ('problem', 'items'),
    [
        ('used twice', [('x', 'set: {A: 1}'), ('x', 'set: {A: 1}')]),
        ('sets and removes A', [('x', 'set: {A: 1}\n    remove: [A]')]),
    ],
)
def test_config_edits(tmp_path, problem, items):
    assert load_config().edits_for('tpl-MNI152NLin6Asym')[0].id == 'Diedrichsen2009-source'
    entries = ''.join(
        f'\n  - id: {ident}\n    template: {T}\n    path: a.json\n    why: A reason for it.'
        f'\n    {body}'
        for ident, body in items
    )
    text = (CONFIG_DIR / '2.0.0.yaml').read_text().replace('\nedits:', f'\nedits:{entries}', 1)
    (tmp_path / 'config.yaml').write_text(text)
    with pytest.raises(ConfigError, match=problem):
        load_config(tmp_path / 'config.yaml')


def test_documented_codes():
    assert set(TRANSFORMS) == {f'T{i:02d}' for i in range(1, 12)}
    assert {'M201', 'M203', 'M204', 'M205', 'M211', 'M212'} <= set(CODES)
    assert not CODES['M201'][0] and not CODES['M205'][0] and CODES['M204'][0]
    assert not CODES['M203'][0] and CODES['M211'][0] and not CODES['M212'][0]


@pytest.fixture(scope='module')
def archive(skeleton_v2):
    snapshots = load_v2_zip(skeleton_v2)
    config, headers = load_config(), HeaderIndex.bundled()
    plans = {name: plan_template(s, config, headers, date=DATE) for name, s in snapshots.items()}
    return snapshots, plans


def test_archive_legacy_gate(archive, skeleton):
    """No plan drops a name of the legacy skeleton (M301), with the zip's exact names."""
    legacy = load_legacy_zip(skeleton)
    for name, plan in archive[1].items():
        assert check_gate(plan.content.files, plan.fragment, legacy[name]) == [], name


def test_archive_previous_names(archive, skeleton):
    """Without the legacy zip, the gate checks every name the zip lists (and passes)."""
    legacy = load_legacy_zip(skeleton)
    for name, snapshot in archive[0].items():
        assert previous_names(snapshot) >= legacy[name], name
        assert archive[1][name].gate == [], name


def test_golden_res(archive):
    """The res blocks of the migrated Archive (``TFMGR_UPDATE_GOLDEN=1`` writes them)."""
    table = res_table(archive[1])
    if os.getenv('TFMGR_UPDATE_GOLDEN'):
        GOLDEN.write_text(table)
    assert table == GOLDEN.read_text()


def test_archive(archive):
    """What the transforms write; the errors that remain (WP5)."""
    snapshots, plans = archive
    assert [name for name, p in plans.items() if p.blocked] == []
    # Strict-clean with their licenses and atlases (and a README.md)
    flip = {
        'tpl-MNI152NLin6Sym',
        'tpl-MNI305',
        'tpl-MNIColin27',
        'tpl-NMT31Sym',
        'tpl-SUIT',
        'tpl-onavg',
    }
    assert {name for name, p in plans.items() if p.content.flip} == flip
    done = Counter(
        c for p in plans.values() for codes in p.content.transforms.values() for c in codes
    )
    assert {c: n for c, n in done.items() if TRANSFORM.match(c)} == {
        'T01': 125,
        'T02': 33,
        'T03': 4,
        'T04': 22,
        'T05': 7,
        'T06': 26,  # MNIInfant: its edits leave nothing to T06
        'T07': 76,
        'T08': 48,
        'T11': 6,
    }
    # Every edit of the config writes its file once
    edits = {c: n for c, n in done.items() if not TRANSFORM.match(c)}
    assert edits == {e.id: 1 for e in load_config().edits}
    errors = Counter(
        i.code for p in plans.values() for i in p.content.after if i.severity == 'error'
    )
    # VALiDATe29 has no versions (TF301) until it flips
    assert errors == {'TF301': 2, 'TF314': 24, 'TF340': 24, 'TF508': 6}
    findings = Counter(f.code for p in plans.values() for f in p.findings)
    assert findings == {'M201': 24, 'M205': 24, 'M207': 6, 'M208': 4, 'M210': 2}
    frozen = sorted(f'{n}/{o}' for n, p in plans.items() for o, v in p.rows.items() if v == NA)
    # 27 from the names (16 files removed by decisions of 2026-12-11) and T05; 25 renamed tables
    # T01 or T03 rewrite; 31 fsaverage tables split by hemisphere; 2 dhcpVol sidecars left empty
    assert len(frozen) == 85
    assert sum('tpl-fsaverage/' in f for f in frozen) == 32
    assert (
        'tpl-MNI152NLin6Asym/tpl-MNI152NLin6Asym_res-01_atlas-Diedrichsen2009_dseg.json' in frozen
    )
    for name, p in plans.items():
        files = p.entries(snapshots[name])
        assert check_fragment(dump_fragment(p.fragment), files) == [], name


def test_archive_idempotent(archive):
    """Planning the migrated Archive writes nothing (decisions no longer match: M108)."""
    snapshots, plans = archive
    config, bundled = load_config(), HeaderIndex.bundled()
    facts = LabelIndex.bundled()
    for name, p in plans.items():
        snap = snapshots[name]
        result = p.names.new_paths(snap.entries)
        headers, labels = {}, {}
        for old, new in result.items():
            h, _ = bundled.get(f'{name}/{old}', snap.entries[old].md5)
            if h is not None:
                headers[f'{name}/{new}'] = replace(h, path=f'{name}/{new}')
            lab, _ = facts.get(f'{name}/{old}', snap.entries[old].md5)
            if lab is not None:
                labels[f'{name}/{new}'] = replace(lab, path=f'{name}/{new}')
        assigned = {
            f'{name}/{result[path]}': {'res': key, 'why': 'Follows its file.'}
            for path, key in config.assigned(name).items()
        }
        migrated = Snapshot(name, p.entries(snap), tuple(p.fragment))
        moved = replace(config, res_assign=assigned)
        index = LabelIndex(labels, facts.tables)
        again = plan_template(migrated, moved, HeaderIndex(headers), date=DATE, labels=index)
        assert (again.names.renames, again.names.removed) == ({}, {}), name
        assert again.content.writes == {}, name
        assert again.result == p.result, name
        # The notes of the label check recur; M210 is about a rebuild, done once
        same = Counter(f.code for f in p.findings if f.code[:2] == 'M2' and f.code != 'M210')
        assert Counter(f.code for f in again.findings if f.code[:2] == 'M2') == same, name
        assert {f.code for f in again.findings if f.code[:2] == 'M1'} <= {'M108'}, name


def test_plan_names_unchanged(archive):
    """The content plan does not change the names."""
    snapshots, plans = archive
    config, headers = load_config(), HeaderIndex.bundled()
    for name in ('tpl-MNI152NLin2009cAsym', 'tpl-RESILIENT'):
        names = plan_names(snapshots[name], config, headers)
        assert names.renames == plans[name].names.renames
        content = plan_content(snapshots[name], names, config, date=DATE)
        assert content.writes == plans[name].content.writes
