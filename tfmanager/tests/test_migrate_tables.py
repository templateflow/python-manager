"""Lookup and participants tables of the migration (T01 to T03) and their check (M206-M210)."""

import json
import shutil
from dataclasses import replace

import pytest
import yaml

from tfmanager.migrate.config import (
    CONFIG_DIR,
    Config,
    ConfigError,
    Layout,
    Participants,
    load_config,
)
from tfmanager.migrate.content import TRANSFORMS
from tfmanager.migrate.engine import plan_template
from tfmanager.migrate.findings import CODES
from tfmanager.migrate.labels import LabelIndex, Labels, table_id
from tfmanager.tests.test_migrate_content import CONFIG as BASE
from tfmanager.tests.test_migrate_content import DATE, GRID2, T, annexed, facts, template

CONFIG = Config(
    version='2.0.0',
    policies={'res_key': 'zoom', 'content_change': 'freeze', 'flip': 'when-clean'},
    licenses=BASE.licenses,
)


def labels(snap, values: dict, tables: dict | None = None) -> LabelIndex:
    """Label facts: ``{path: values}`` (a set, ``None`` for non-integer, or a table id)."""
    out = {}
    for path, v in values.items():
        entry = snap.entries[path]
        if isinstance(v, str):
            rows = (tables or {})[v]
            out[f'{T}/{path}'] = Labels(
                f'{T}/{path}', entry.md5, frozenset(r[0] for r in rows), 0.0, v
            )
        elif isinstance(v, tuple):
            out[f'{T}/{path}'] = Labels(f'{T}/{path}', entry.md5, v[0], v[1])
        else:
            out[f'{T}/{path}'] = Labels(f'{T}/{path}', entry.md5, v and frozenset(v))
    return LabelIndex(out, tables or {})


def plan(snap, config=CONFIG, values=None, tables=None, grids=None):
    return plan_template(
        snap, config, facts(snap, grids), date=DATE, labels=labels(snap, values or {}, tables)
    )


def codes(p) -> list[tuple[str, str]]:
    return sorted((f.code, f.path) for f in p.findings if f.code not in ('M201', 'M205', 'M212'))


def table(p, path: str) -> list[list[str]]:
    return [line.split('\t') for line in p.content.files[path].decode().splitlines()]


def test_documented():
    assert {'T01', 'T02', 'T03'} <= set(TRANSFORMS)
    assert {c: CODES[c][0] for c in ('M202', 'M206', 'M207', 'M208', 'M209', 'M210')} == {
        'M202': False,
        'M206': True,
        'M207': False,
        'M208': False,
        'M209': True,
        'M210': False,
    }


def test_format():
    """Tables of BIDS columns: format only (quotes, CRLF, blank lines, empty cells, order)."""
    dseg = 'tpl-Test_atlas-A_dseg.tsv'
    snap = template(
        {
            dseg: 'index\tname\tcolor\r\n2\t"B b" \t\r\n\r\n1\tA\t#ff0000\r\n',
            'tpl-Test_atlas-A_res-1_dseg.nii.gz': None,
            'tpl-Test_atlas-B_dseg.tsv': 'index\tname\n1\tA\n',
            'tpl-Test_atlas-B_res-1_dseg.nii.gz': None,
        }
    )
    p = plan(
        snap,
        values={
            'tpl-Test_atlas-A_res-1_dseg.nii.gz': {0, 1, 2},
            'tpl-Test_atlas-B_res-1_dseg.nii.gz': {0, 1},
        },
    )
    assert table(p, dseg) == [
        ['index', 'name', 'color'],
        ['1', 'A', '#ff0000'],
        ['2', 'B b', 'n/a'],
    ]
    assert p.content.transforms[dseg] == ('T01',)
    assert 'tpl-Test_atlas-B_dseg.tsv' not in p.content.writes
    assert p.rows == {}  # changed in place: no row
    assert codes(p) == []


LAYOUT = Layout(
    id='X-table',
    count={T: 1},
    header=('Index', 'Full_Name', 'Abbr', 'R', 'G', 'B', 'Level', 'Map'),
    why='A test layout.',
    columns={
        'index': 'Index',
        'name': 'Full_Name',
        'abbreviation': {'from': 'Abbr', 'values': {'SCGM': 'SGM'}},
        'color': {'rgb': ['R', 'G', 'B']},
        'level': 'Level',
        'mapping': {'from': 'Map', 'values': {'10': '9'}},
    },
    describe={'level': {'Description': 'The level of the region.'}},
)


def test_layout():
    dseg = 'tpl-Test_atlas-X_dseg.tsv'
    snap = template(
        {
            dseg: 'Index\tFull_Name\tAbbr\tR\tG\tB\tLevel\tMap\n'
            '3\tSubcortical\tSCGM\t255\t0\t16\t2\t10\n1\tCortex\tCGM\t0\t0\t0\t1\t8\n',
            'tpl-Test_dseg.json': json.dumps({'Opacity': {'Description': 'Display setting.'}}),
            'tpl-Test_atlas-X_res-1_dseg.nii.gz': None,
        }
    )
    config = replace(CONFIG, layouts=(LAYOUT,))
    p = plan(snap, config, values={'tpl-Test_atlas-X_res-1_dseg.nii.gz': {0, 1, 3}})
    assert table(p, dseg) == [
        ['index', 'name', 'abbreviation', 'color', 'level', 'mapping'],
        ['1', 'Cortex', 'CGM', '#000000', '1', '8'],
        ['3', 'Subcortical', 'SGM', '#ff0010', '2', '9'],
    ]
    side = json.loads(p.content.files['tpl-Test_atlas-X_dseg.json'])
    assert side == {'level': {'Description': 'The level of the region.'}}
    # The description of a column no table has: removed (an empty sidecar goes, n/a row)
    assert 'tpl-Test_dseg.json' not in p.content.files
    assert p.rows == {'tpl-Test_dseg.json': 'n/a'}
    assert codes(p) == []
    # Planning the result again changes nothing
    again = replace(snap, entries=p.entries(snap))
    assert (
        plan(
            again, config, values={'tpl-Test_atlas-X_res-1_dseg.nii.gz': {0, 1, 3}}
        ).content.writes
        == {}
    )


def test_layout_findings():
    snap = template({'tpl-Test_atlas-X_dseg.tsv': 'Index\tFull_Name\n1\tA\n'})
    p = plan(snap)
    assert codes(p) == [('M209', 'tpl-Test_atlas-X_dseg.tsv')]
    proposal = next(f.proposal for f in p.findings if f.code == 'M209')
    assert '- id: Test-table\n  count: {tpl-Test: 1}\n  header: ["Index", "Full_Name"]' in proposal
    # A layout that matches fewer tables than it says, and two layouts for one table
    other = replace(
        LAYOUT,
        id='Y',
        header=('Index', 'Full_Name'),
        columns={'index': 'Index', 'name': 'Full_Name'},
        describe={},
    )
    p = plan(snap, replace(CONFIG, layouts=(LAYOUT, other)))
    assert codes(p) == [('M108', 'tables.layouts/X-table')]
    p = plan(snap, replace(CONFIG, layouts=(other, replace(other, id='Z'))))
    assert ('M209', 'tpl-Test_atlas-X_dseg.tsv') in codes(p)
    # Rows with more or fewer cells than columns
    for row, cells in (('1\tA\tB', 3), ('1', 1)):
        snap = template({'tpl-Test_atlas-X_dseg.tsv': f'Index\tFull_Name\n{row}\n'})
        p = plan(snap, replace(CONFIG, layouts=(other,)))
        assert codes(p) == [('M209', 'tpl-Test_atlas-X_dseg.tsv')]
        assert f'row 2: {cells} cells, 2 columns' in next(
            f.message for f in p.findings if f.code == 'M209'
        )
    # Colors out of range
    snap = template(
        {
            'tpl-Test_atlas-X_dseg.tsv': 'Index\tFull_Name\tAbbr\tR\tG\tB\tLevel\tMap\n'
            '1\tA\tA\t256\t0\t0\t1\t1\n'
        }
    )
    p = plan(snap, replace(CONFIG, layouts=(LAYOUT,)))
    assert codes(p) == [('M209', 'tpl-Test_atlas-X_dseg.tsv')]
    assert 'not 0-255' in p.findings[-1].message or any(
        'not 0-255' in f.message for f in p.findings
    )


def test_headerless_and_hemispheres():
    d99, lr = 'tpl-Test_atlas-D_dseg.tsv', 'tpl-Test_atlas-F_dseg.tsv'
    snap = template(
        {
            d99: ' 2 8Bm\n 10 v23a b\n',
            lr: 'Left\tRight\tstructure\n2\t2\tCC \n5\t6\tCaudate\n',
        }
    )
    headerless = Layout(
        id='D',
        count={T: 1},
        header=None,
        paths=(d99,),
        fields=('index', 'name'),
        columns={'index': 'index', 'name': 'name'},
        why='No header.',
    )
    split = Layout(
        id='F',
        count={T: 1},
        header=('Left', 'Right', 'structure'),
        why='Left and right.',
        split_hemi={'L': 'Left', 'R': 'Right'},
        # The split gives a column hemi; the table calls it hemisphere (hemi is an entity)
        columns={'index': 'index', 'name': 'structure', 'hemisphere': 'hemi'},
        describe={
            'hemisphere': {
                'Description': 'The hemisphere.',
                'Levels': {'L': 'left', 'R': 'right'},
            }
        },
    )
    p = plan(snap, replace(CONFIG, layouts=(headerless, split)))
    assert table(p, d99) == [['index', 'name'], ['2', '8Bm'], ['10', 'v23a b']]
    assert table(p, lr) == [
        ['index', 'name', 'hemisphere'],
        ['2', 'CC', 'n/a'],
        ['5', 'Caudate', 'L'],
        ['6', 'Caudate', 'R'],
    ]
    again = replace(snap, entries=p.entries(snap))
    config = replace(CONFIG, layouts=(headerless, split))
    assert plan(again, config).content.writes == {}
    sidecar = json.loads(p.content.files['tpl-Test_atlas-F_dseg.json'])
    assert sidecar['hemisphere']['Levels'] == {
        'L': 'left',
        'R': 'right',
    }


GIFTI = Layout(
    id='S',
    count={T: 1},
    header=('index', 'hemi', 'name', 'color'),
    rebuild='gifti',
    prefer={'den': '164k'},
    why='From the GIFTI files.',
)
OLD = 'index\themi\tname\tcolor\n65793\tL\tA\t#010101ff\n65793\tR\tA\t#010101ff\n'


def _surface(atlas: str, dens=('164k',)) -> dict:
    files = {f'tpl-Test_atlas-{atlas}_dseg.tsv': OLD}
    for hemi in 'LR':
        for den in dens:
            files[f'tpl-Test_hemi-{hemi}_atlas-{atlas}_den-{den}_dseg.label.gii'] = None
    return files


def test_rebuild_gifti():
    left = [(0, 'Medial wall', '#010101'), (1, 'LH_A', '#ff0000')]
    right = [(0, 'Medial wall', '#010101'), (1, 'RH_A', '#ff0000')]
    gray = [(0, 'Medial wall', '#010101'), (1, 'A', '#464646')]
    native = [(0, 'Medial wall', '#010101'), (1, 'A', '#4614aa')]
    tables = {table_id(t): t for t in (left, right, gray, native)}
    # Hemispheres differ: one table each, the old one goes (n/a row)
    snap = template(_surface('S'))
    values = {
        p: table_id(left if 'hemi-L' in p else right) for p in snap.entries if p.endswith('.gii')
    }
    p = plan(snap, replace(CONFIG, layouts=(GIFTI,)), values, tables)
    assert 'tpl-Test_atlas-S_dseg.tsv' not in p.content.files
    assert table(p, 'tpl-Test_hemi-L_atlas-S_dseg.tsv') == [
        ['index', 'name', 'color'],
        ['0', 'Medial wall', '#010101'],
        ['1', 'LH_A', '#ff0000'],
    ]
    assert table(p, 'tpl-Test_hemi-R_atlas-S_dseg.tsv')[2] == ['1', 'RH_A', '#ff0000']
    assert p.rows == {'tpl-Test_atlas-S_dseg.tsv': 'n/a'}
    assert codes(p) == []
    # Densities disagree: the preferred one wins (M210); hemispheres agree: one table
    snap = template(_surface('S', dens=('10k', '164k')))
    values = {
        p: table_id(native if '164k' in p else gray) for p in snap.entries if p.endswith('.gii')
    }
    p = plan(snap, replace(CONFIG, layouts=(GIFTI,)), values, tables)
    assert table(p, 'tpl-Test_atlas-S_dseg.tsv')[2] == ['1', 'A', '#4614aa']
    assert codes(p) == [('M210', 'tpl-Test_atlas-S_dseg.tsv')] * 2
    # Without a preference, or without facts: blocked
    p = plan(snap, replace(CONFIG, layouts=(replace(GIFTI, prefer={}),)), values, tables)
    assert ('M209', 'tpl-Test_atlas-S_dseg.tsv') in codes(p) and p.blocked
    p = plan(snap, replace(CONFIG, layouts=(GIFTI,)))
    assert {c for c, _ in codes(p)} == {'M110'}


def test_sources(tmp_path):
    (tmp_path / 'tables').mkdir()
    good = 'index\tname\tlevel\n1\tA\t1\n'
    (tmp_path / 'tables' / 'a.tsv').write_text(good)
    entry = {
        'id': 'A-source',
        'template': T,
        'path': 'tpl-Test_atlas-A_dseg.tsv',
        'file': 'a.tsv',
        'describe': {'level': {'Description': 'The level of the label.'}},
        'evidence': 'https://example.org/a, the table of the atlas.',
        'why': 'No table before.',
    }
    head = (CONFIG_DIR / '2.0.0.yaml').read_text().split('\natlas_labels:')[0]

    license = {
        'id': 'Test',
        'template': T,
        'license': 'CC0-1.0',
        'basis': 'upstream',
        'url': 'https://example.org/test',
        'quote': 'No rights reserved.',
        'retrieved': '2027-01-01',
        'why': 'The license of the test template.',
        'license_file': 'keep',
    }

    def config(**changes):
        path = tmp_path / 'c.yaml'
        path.write_text(
            head
            + '\ntables:\n  sources:\n    - '
            + json.dumps({**entry, **changes})
            + '\nlicenses:\n  table:\n    - '
            + json.dumps(license)
            + '\n'
        )
        return load_config(path)

    snap = template({'tpl-Test_atlas-A_res-1_dseg.nii.gz': None})
    p = plan(snap, config(), values={'tpl-Test_atlas-A_res-1_dseg.nii.gz': {0, 1}})
    assert p.content.files['tpl-Test_atlas-A_dseg.tsv'] == good.encode()
    assert p.content.transforms['tpl-Test_atlas-A_dseg.tsv'] == ('T02',)
    assert 'level' in json.loads(p.content.files['tpl-Test_atlas-A_dseg.json'])
    assert codes(p) == []
    p = plan(snap, config(replace=True), values={'tpl-Test_atlas-A_res-1_dseg.nii.gz': {0, 1}})
    assert codes(p)[0] == ('M108', 'tables.sources/A-source')
    # A table the source replaces is not converted: no layout needed for its header
    values = {'tpl-Test_atlas-A_res-1_dseg.nii.gz': {0, 1}}
    old = template({**dict.fromkeys(values), 'tpl-Test_atlas-A_dseg.tsv': 'Label\tIndex\nB\t0\n'})
    p = plan(old, config(replace=True), values=values)
    assert p.content.files['tpl-Test_atlas-A_dseg.tsv'] == good.encode()
    assert p.content.transforms['tpl-Test_atlas-A_dseg.tsv'] == ('T02',)
    assert codes(p) == []
    p = plan(old, config(), values=values)
    assert ('M209', 'tpl-Test_atlas-A_dseg.tsv') in codes(p)
    # Planning the result again writes nothing, whatever replace says
    side = plan(snap, config(), values=values).content.files['tpl-Test_atlas-A_dseg.json']
    done = template(
        {
            **dict.fromkeys(values),
            'tpl-Test_atlas-A_dseg.tsv': good,
            'tpl-Test_atlas-A_dseg.json': side.decode(),
        }
    )
    for replaces in (False, True):
        p = plan(done, config(replace=replaces), values=values)
        assert not {'tpl-Test_atlas-A_dseg.tsv', 'tpl-Test_atlas-A_dseg.json'} & set(
            p.content.transforms
        )
        assert codes(p) == []
    for change, message in [
        ({'file': 'b.tsv'}, 'no file tables/b.tsv'),
        ({'file': 'x/../a.tsv'}, 'leaves tables/'),
        ({'describe': {}}, 'describe level'),
    ]:
        with pytest.raises(ConfigError, match=message):
            config(**change)
    (tmp_path / 'tables' / 'b.tsv').write_text('name\tindex\n"A"\t1\n')
    with pytest.raises(ConfigError, match='start with index, name'):
        config(file='b.tsv', describe={})


NKI = Participants(
    id='P',
    template=T,
    header=('ID', 'AGE', 'M/F'),
    columns={'source_id': 'ID', 'age': 'AGE', 'sex': 'M/F'},
    describe={
        'age': {'Description': 'The age.', 'Units': 'years'},
        'sex': {'Description': 'The sex.'},
    },
    why='A test.',
)


def test_participants():
    path = 'tpl-Test_participants.tsv'
    snap = template({path: 'ID\tAGE\tM/F\nOAS1_01\t20\tF\nOAS1_02\t30\tM\n'})
    p = plan(snap, replace(CONFIG, participants=(NKI,)))
    assert table(p, path) == [
        ['participant_id', 'source_id', 'age', 'sex'],
        ['sub-OAS101', 'OAS1_01', '20', 'F'],
        ['sub-OAS102', 'OAS1_02', '30', 'M'],
    ]
    side = json.loads(p.content.files['tpl-Test_participants.json'])
    assert list(side) == ['participant_id', 'source_id', 'age', 'sex']
    assert side['age'] == {'Description': 'The age.', 'Units': 'years'}
    # Converted already: nothing to do; no entry for a table to convert: blocked
    again = replace(snap, entries=p.entries(snap))
    assert plan(again, replace(CONFIG, participants=(NKI,))).content.writes == {}
    assert codes(plan(snap)) == [('M209', path)]
    # Columns that differ from the config's; a config for a template without the table
    other = replace(
        NKI, header=('ID', 'AGE', 'SEX'), columns={'source_id': 'ID', 'age': 'AGE', 'sex': 'SEX'}
    )
    assert codes(plan(snap, replace(CONFIG, participants=(other,)))) == [
        ('M108', 'participants/P')
    ]
    empty = template({})
    assert codes(plan(empty, replace(CONFIG, participants=(NKI,)))) == [('M108', 'participants/P')]


def test_participants_from_file():
    """A template with no participants table gets the one its config entry cites."""
    path = 'tpl-Test_participants.tsv'
    cited = replace(
        NKI,
        header=('id0', 'id1'),
        columns={'source_id': 'id0', 'scan_id': 'id1', 'age': None, 'sex': None},
        describe={**NKI.describe, 'scan_id': {'Description': 'The scan.'}},
        file='sample.tsv',
        data=b'id0\tid1\n101\t7\n102\t8\n',
    )
    empty = template({})
    p = plan(empty, replace(CONFIG, participants=(cited,)))
    assert table(p, path) == [
        ['participant_id', 'source_id', 'scan_id', 'age', 'sex'],
        ['sub-101', '101', '7', 'n/a', 'n/a'],
        ['sub-102', '102', '8', 'n/a', 'n/a'],
    ]
    side = json.loads(p.content.files['tpl-Test_participants.json'])
    assert list(side) == ['participant_id', 'source_id', 'scan_id', 'age', 'sex']
    assert codes(p) == []
    # Planning the result again writes nothing; a table of the template is not replaced
    again = replace(empty, entries=p.entries(empty))
    assert plan(again, replace(CONFIG, participants=(cited,))).content.writes == {}
    own = template({path: 'ID\tAGE\tM/F\nA_1\t20\tF\n'})
    assert codes(plan(own, replace(CONFIG, participants=(cited,)))) == [('M108', 'participants/P')]


def test_participants_file_errors(tmp_path):
    data = yaml.safe_load(CONFIG_DIR.joinpath('2.0.0.yaml').read_text())
    pnc = next(p for p in data['participants'] if p['id'] == 'PNC')
    for change, message in [
        ({'file': 'none.tsv'}, 'no file participants/none.tsv'),
        ({'header': ['id0', 'ID1'], 'columns': {'source_id': 'id0'}}, 'are not its header'),
    ]:
        item = {**pnc, **change}
        if 'columns' in change:
            item['describe'] = {}
        data['participants'] = [item]
        path = tmp_path / 'config.yaml'
        path.write_text(yaml.safe_dump(data))
        skip = shutil.ignore_patterns('*.yaml')
        shutil.copytree(CONFIG_DIR, tmp_path, dirs_exist_ok=True, ignore=skip)
        with pytest.raises(ConfigError, match=message):
            load_config(path)


def test_participants_repeats():
    path = 'tpl-Test_participants.tsv'
    rows = 'ID\tAGE\tM/F\nA_1\t20\tF\nB_2\t30\tM\nA_1\t20\tM\n'
    snap = template({path: rows})
    assert codes(plan(snap, replace(CONFIG, participants=(NKI,)))) == [('M209', path)]
    images = {'images': {'Description': 'How many images of the participant.'}}
    merged = replace(
        NKI,
        repeats='images',
        set={'A_1': {'sex': 'F'}},
        evidence='Upstream.',
        describe={**NKI.describe, **images},
    )
    p = plan(snap, replace(CONFIG, participants=(merged,)))
    assert table(p, path) == [
        ['participant_id', 'source_id', 'age', 'sex', 'images'],
        ['sub-A1', 'A_1', '20', 'F', '2'],
        ['sub-B2', 'B_2', '30', 'M', '1'],
    ]
    # Rows that still differ, and corrections of nobody
    p = plan(snap, replace(CONFIG, participants=(replace(merged, set={}),)))
    assert codes(p) == [('M209', path)]
    p = plan(
        snap,
        replace(
            CONFIG, participants=(replace(merged, set={'A_1': {'sex': 'F'}, 'C': {'sex': 'F'}}),)
        ),
    )
    assert codes(p) == [('M108', 'participants/P')]


def test_check_labels():
    dseg = 'tpl-Test_atlas-A_dseg.tsv'
    snap = template(
        {
            dseg: 'index\tname\n1\tA\n2\tB\n3\tC\n',
            'tpl-Test_atlas-A_res-1_dseg.nii.gz': None,
            'tpl-Test_atlas-A_res-2_dseg.nii.gz': None,
            'tpl-Test_res-1_desc-x_dseg.nii.gz': None,
            'tpl-Test_res-1_desc-y_dseg.nii.gz': None,
            'tpl-Test_res-1_desc-z_dseg.nii.gz': None,
            'tpl-Test_dseg.tsv': 'index\tname\n1\tA\n',
            'tpl-Test_atlas-P_res-1_probseg.nii.gz': None,
            'tpl-Test_atlas-P_probseg.tsv': 'index\tname\n1\tA\n2\tB\n',
            'tpl-Test_atlas-Q_res-1_probseg.nii.gz': None,
        }
    )
    values = {
        'tpl-Test_atlas-A_res-1_dseg.nii.gz': {-1, 0, 1},
        'tpl-Test_atlas-A_res-2_dseg.nii.gz': {0, 1, 4},  # 4 has no row; 2, 3 no voxel
        'tpl-Test_res-1_desc-x_dseg.nii.gz': None,  # not integer
        'tpl-Test_res-1_desc-y_dseg.nii.gz': (frozenset({0, 1}), 0.01),  # scaled
        'tpl-Test_res-1_desc-z_dseg.nii.gz': (frozenset({0, 1}), 1e-8),  # rounding error
    }
    grids = {
        'tpl-Test_atlas-P_res-1_probseg.nii.gz': {**GRID, 'volumes': (3,)},
        'tpl-Test_atlas-Q_res-1_probseg.nii.gz': {**GRID, 'volumes': (2,)},
        'tpl-Test_atlas-A_res-2_dseg.nii.gz': GRID2,
    }
    p = plan(snap, values=values, grids=grids)
    found = {
        (f.code, f.path): f.message for f in p.findings if f.code not in ('M201', 'M205', 'M212')
    }
    assert sorted(found) == [
        ('M202', 'tpl-Test_atlas-Q_res-1_probseg.nii.gz'),
        ('M206', 'tpl-Test_atlas-A_res-2_dseg.nii.gz'),
        ('M206', 'tpl-Test_atlas-P_res-1_probseg.nii.gz'),
        ('M207', dseg),
        ('M208', 'tpl-Test_res-1_desc-x_dseg.nii.gz'),
        ('M208', 'tpl-Test_res-1_desc-y_dseg.nii.gz'),
    ]
    assert found[('M206', 'tpl-Test_atlas-A_res-2_dseg.nii.gz')].startswith('1 label values')
    assert found[('M207', dseg)] == '2 rows label no voxel or vertex of its images: 2, 3.'
    assert '3 volumes' in found[('M206', 'tpl-Test_atlas-P_res-1_probseg.nii.gz')]
    assert p.blocked
    # Missing or stale facts
    p = plan(snap, values={}, grids=grids)
    assert ('M110', 'tpl-Test_atlas-A_res-1_dseg.nii.gz') in codes(p)
    index = facts(snap, grids)
    del index.headers[f'{T}/tpl-Test_atlas-P_res-1_probseg.nii.gz']
    p = plan_template(snap, CONFIG, index, date=DATE, labels=labels(snap, values))
    assert ('M110', 'tpl-Test_atlas-P_res-1_probseg.nii.gz') in codes(p)


GRID = {'zooms': [1.0, 1.0, 1.0], 'shape': [10, 10, 10], 'origin': [-5.0, -5.0, -5.0]}


@pytest.mark.parametrize(
    ('change', 'message'),
    [
        ({'header': None}, 'needs fields and paths'),
        ({'fields': ['index', 'name']}, 'fields are for tables without header'),
        ({'columns': {'index': 'Index', 'name': 'Nope'}}, 'no column Nope'),
        ({'describe': {}}, "describe exactly the extra columns \\['level'\\]"),
        ({'prefer': {'size': 'big'}}, 'unknown entities size'),
    ],
)
def test_config_layouts(tmp_path, change, message):
    entry = {
        'id': 'L',
        'count': {T: 1},
        'header': ['Index', 'Name', 'Level'],
        'columns': {'index': 'Index', 'name': 'Name', 'level': 'Level'},
        'describe': {'level': {'Description': 'The level of the label.'}},
        'why': 'A test layout.',
    }
    head = (CONFIG_DIR / '2.0.0.yaml').read_text().split('\natlas_labels:')[0]
    path = tmp_path / 'c.yaml'
    path.write_text(head + '\ntables:\n  layouts:\n    - ' + json.dumps(entry) + '\n')
    assert load_config(path).layouts[0].id == 'L'
    path.write_text(
        head + '\ntables:\n  layouts:\n    - ' + json.dumps({**entry, **change}) + '\n'
    )
    with pytest.raises(ConfigError, match=message):
        load_config(path)


def test_annexed_tables_untouched():
    snap = template({'tpl-Test_atlas-A_dseg.tsv': None})
    snap.entries['tpl-Test_atlas-A_dseg.tsv'] = annexed('tpl-Test_atlas-A_dseg.tsv')
    assert plan(snap).content.writes.keys() <= {'template_description.json'}


PARTICIPANTS = {
    'id': 'P',
    'template': T,
    'header': ['ID', 'AGE'],
    'columns': {'source_id': 'ID', 'age': 'AGE'},
    'describe': {'age': {'Description': 'The age of the participant.', 'Units': 'years'}},
    'why': 'A test of participants.',
}


@pytest.mark.parametrize(
    ('change', 'message'),
    [
        ({'columns': {'source_id': 'ID', 'age': 'Age'}}, 'no column Age'),
        ({'describe': {}}, "describe exactly \\['age'\\]"),
        ({'repeats': 'images'}, "describe exactly \\['age', 'images'\\]"),
        ({'set': {'A': {'sex': 'F'}}, 'evidence': 'Upstream says so, checked.'}, 'set A: no'),
        ({'set': {'A': {'age': '3'}}}, 'evidence'),
    ],
)
def test_config_participants(tmp_path, change, message):
    head = (CONFIG_DIR / '2.0.0.yaml').read_text().split('\nparticipants:')[0]
    shutil.copytree(CONFIG_DIR / 'tables', tmp_path / 'tables')  # of tables.sources
    path = tmp_path / 'c.yaml'
    path.write_text(head + '\nparticipants:\n  - ' + json.dumps(PARTICIPANTS) + '\n')
    assert load_config(path).participants[0].id == 'P'
    path.write_text(head + '\nparticipants:\n  - ' + json.dumps({**PARTICIPANTS, **change}) + '\n')
    with pytest.raises(ConfigError, match=message):
        load_config(path)
    twice = [PARTICIPANTS, {**PARTICIPANTS, 'id': 'Q'}]
    path.write_text(head + '\nparticipants: ' + json.dumps(twice) + '\n')
    with pytest.raises(ConfigError, match='listed twice'):
        load_config(path)


def test_bundled_sources():
    """Each file of tables/ is the table of one source, and each source has its own file."""
    sources = load_config().sources
    files = sorted(p.name for p in (CONFIG_DIR / 'tables').iterdir())
    assert files == sorted(s.file for s in sources)
    assert all(s.file == s.path for s in sources)
