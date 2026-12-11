"""T04: the atlases table from the cited rows of the config; edits that create sidecars;
Authors and Curators as "Family I" (T06)."""

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from tfmanager.migrate.atlases import SIDECAR_FIELDS
from tfmanager.migrate.config import CONFIG_DIR, Atlas, ConfigError, Edit, load_config
from tfmanager.migrate.content import description
from tfmanager.migrate.findings import CODES
from tfmanager.migrate.res import ResPlan
from tfmanager.migrate.snapshot import Snapshot
from tfmanager.tests.test_migrate_content import CONFIG, DESC, README, T, plan, template, written
from tfmanager.tests.test_migrate_licensing import MIT_TEXT, entry

TABLE = f'{T}_atlases.tsv'
SIDECAR = {
    'Name': 'Atlas A',
    'Authors': ['Doe, J.'],
    'License': 'See LICENSE file',
    'ShortDesc': 'A',
    'BIDSVersion': '1.1.0',
    'Description': 'The labels of A.',
    'Provenance': 'Converted with a tool.',
}


def row(atlas: str, **columns) -> Atlas:
    return Atlas(
        template=T,
        atlas=atlas,
        columns={'name': f'Atlas {atlas}', **columns},
        evidence='The paper of the atlas.',
    )


def config(*rows, licensed=('A', 'B')):
    licenses = tuple(entry(a, 'MIT', atlas=a) for a in licensed)
    return replace(
        CONFIG, licenses=(*CONFIG.licenses, *licenses), license_texts=(MIT_TEXT,), atlases=rows
    )


def codes(p):
    return sorted((f.code, f.path) for f in p.findings if f.code in ('M108', 'M212'))


def snapshot(**extra):
    return template(
        {
            f'{T}_res-1_T1w.nii.gz': None,
            f'{T}_atlas-A_res-1_label-X_probseg.nii.gz': None,
            f'{T}_atlas-A_probseg.json': json.dumps(SIDECAR),
            f'{T}_atlas-B_res-1_label-X_probseg.nii.gz': None,
            'README.md': README,
            **extra,
        }
    )


def test_table():
    """One row per atlas, the license from its entry; atlas-level fields leave the sidecars."""
    cfg = config(
        row('A', description='The A atlas.', authors=['Doe J'], curators=['Roe R']),
        row('B', references_and_links=['https://doi.org/10.1/b'], derived_from_atlas='A'),
    )
    snap = snapshot()
    p = plan(snap, config=cfg)
    assert p.content.files[TABLE].decode().splitlines() == [
        'atlas_id\tname\tlicense\tdescription\tauthors\tcurators\treferences_and_links'
        '\tderived_from_atlas',
        'atlas-A\tAtlas A\tMIT\tThe A atlas.\t["Doe J"]\t["Roe R"]\tn/a\tn/a',
        'atlas-B\tAtlas B\tMIT\tn/a\tn/a\tn/a\t["https://doi.org/10.1/b"]\tA',
    ]
    # Fields about the files stay in the sidecar
    assert written(p, f'{T}_atlas-A_probseg.json') == {
        'Description': 'The labels of A.',
        'Provenance': 'Converted with a tool.',
    }
    assert {'Name', 'ShortDesc', 'BIDSVersion', 'License', 'Authors'} <= set(SIDECAR_FIELDS)
    # T08 generates the descriptions
    assert written(p, 'atlas-A_description.json') == {
        'Name': 'Atlas A',
        'License': 'MIT',
        'Description': 'The A atlas.',
        'Authors': ['Doe J'],
        'Curators': ['Roe R'],
    }
    assert p.content.transforms[TABLE] == ('T04',)
    assert p.content.transforms['atlas-B_description.json'] == ('T08',)
    assert codes(p) == []
    assert p.content.flip
    # The table needs the license column: docs/licenses has MIT's text (T07)
    assert 'docs/licenses/MIT.txt' in p.content.files
    # Planning the result again writes nothing
    again = plan(Snapshot(T, p.entries(snap), tuple(p.fragment)), config=cfg)
    assert again.content.writes == {}
    changes = ' '.join(p.content.files['CHANGES'].decode().split())
    assert f'- Atlases: {TABLE} describes the atlases' in changes
    assert 'left 1 JSON sidecar.' in changes
    assert 'atlases.tsv' not in changes.partition('New files:')[2]


def test_pages():
    """An atlas with a page (written by hand, or in the template) gets it as its readme."""
    cfg = config(row('A'), row('B'))
    page = b'# Atlas A\n\nHow the A atlas was made.\n'
    snap = snapshot()
    p = plan(snap, config=cfg, authored={'docs/atlases/A.md': page})
    assert p.content.files[TABLE].decode().splitlines() == [
        'atlas_id\tname\tlicense\treadme',
        'atlas-A\tAtlas A\tMIT\tdocs/atlases/A.md',
        'atlas-B\tAtlas B\tMIT\tn/a',
    ]
    assert p.content.transforms['docs/atlases/A.md'] == ('T10',)
    assert p.content.flip
    assert not [i for i in p.content.after if i.code in ('TF606', 'TF609')]
    # A page already in the template, and no page at all
    p = plan(snapshot(**{'docs/atlases/B.md': page}), config=cfg)
    assert [r.split('\t')[-1] for r in p.content.files[TABLE].decode().splitlines()] == [
        'readme',
        'n/a',
        'docs/atlases/B.md',
    ]
    p = plan(snap, config=cfg)
    assert 'readme' not in p.content.files[TABLE].decode().splitlines()[0]
    # Planning the result again writes nothing
    p = plan(snap, config=cfg, authored={'docs/atlases/A.md': page})
    again = plan(Snapshot(T, p.entries(snap), tuple(p.fragment)), config=cfg)
    assert again.content.writes == {}


def test_missing_rows():
    """An atlas without row (M212) keeps its sidecar; a row without files is stale (M108)."""
    snap = snapshot()
    p = plan(snap, config=config(row('A'), row('C'), licensed=('A', 'C')))
    assert codes(p) == [('M108', f'atlases/{T}/C'), ('M108', 'licenses/C'), ('M212', TABLE)]
    assert 'atlas-B has no row' in next(f.message for f in p.findings if f.code == 'M212')
    assert [r.split('\t')[0] for r in p.content.files[TABLE].decode().splitlines()] == [
        'atlas_id',
        'atlas-A',
    ]
    assert not CODES['M212'][0]
    # No rows at all: no table, and the sidecars stay as they are
    p = plan(snap, config=config())
    assert TABLE not in p.content.files
    assert written(p, f'{T}_atlas-A_probseg.json')['Name'] == 'Atlas A'
    assert codes(p) == [('M212', TABLE)] * 2


def test_created_sidecar():
    """An edit with ``create`` writes the sidecar of a file that has none."""
    side = f'{T}_res-1_T1w.json'
    snap = template({f'{T}_res-01_T1w.nii.gz': None, 'README.md': README})
    edits = (
        Edit(
            'new', T, side, 'What desc-y meant.', set={'Description': 'Formerly y.'}, create=True
        ),
        Edit('orphan', T, f'{T}_res-1_T2w.json', 'No such file.', set={'A': 1}, create=True),
    )
    p = plan(snap, config=replace(CONFIG, edits=edits))
    assert written(p, side) == {'Description': 'Formerly y.'}
    assert p.content.transforms[side] == ('new',)
    assert [(f.code, f.path) for f in p.findings if f.code == 'M108'] == [('M108', 'edits/orphan')]
    # Listed with the new files, not as a correction
    edits = edits[:1]
    p = plan(snap, config=replace(CONFIG, edits=edits))
    changes = p.content.files['CHANGES'].decode()
    assert side in changes.partition('New files:')[2] and 'corrected' not in changes
    again = plan(
        Snapshot(T, p.entries(snap), tuple(p.fragment)), config=replace(CONFIG, edits=edits)
    )
    assert again.content.writes == {}


def test_people():
    """T06 writes "Family, I." forms as "Family I"; other names stay (an edit fixes them)."""
    desc = {
        **DESC,
        'Authors': ['Taylor, P.A.', 'Wu T.-L.', 'Feng Shi'],
        'Curators': ['Esteban O.', 'MacNicol, E'],
    }
    out = description(desc, ResPlan())
    assert out['Authors'] == ['Taylor PA', 'Wu TL', 'Feng Shi']
    assert out['Curators'] == ['Esteban O', 'MacNicol E']


@pytest.fixture
def write_config(tmp_path):
    """A config: 2.0.0.yaml with its atlases replaced (with the tables and texts it cites)."""
    base = tmp_path / 'config'
    shutil.copytree(Path(str(CONFIG_DIR)), base)
    text = (base / '2.0.0.yaml').read_text().split('\natlases:')[0]

    def write(rows):
        path = base / 'c.yaml'
        path.write_text(text + '\n' + yaml.safe_dump({'atlases': rows}, allow_unicode=True))
        return load_config(path)

    return write


ROW = {
    'template': 'tpl-SUIT',
    'atlas': 'Buckner2011',
    'name': 'Resting state network parcellation',
    'evidence': 'The paper of the atlas.',
}


def test_config(write_config):
    config = load_config()
    assert len(config.atlases) == 34
    assert {a.atlas for a in config.atlases_for('tpl-SUIT')} == {'Buckner2011', 'Diedrichsen2009'}
    fsaverage = {a.atlas: a for a in config.atlases_for('tpl-fsaverage')}
    assert fsaverage['Schaefer2018'].columns['derived_from_atlas'] == 'Yeo2011'
    assert write_config([ROW]).atlases[0].columns == {'name': ROW['name']}


@pytest.mark.parametrize(
    ('rows', 'message'),
    [
        ([ROW, ROW], 'listed twice'),
        ([{**ROW, 'atlas': 'Other'}], 'no entry of licenses.table'),
        ([{**ROW, 'authors': ['Buckner, R.L.']}], 'is not "Family I"'),
        ([{**ROW, 'curators': ['Randy Buckner']}], 'is not "Family I"'),
        ([{**ROW, 'derived_from_atlas': 'Buckner2011'}], 'derived from itself'),
        ([{**ROW, 'references_and_links': ['http://example.org']}], 'does not match'),
        ([{k: v for k, v in ROW.items() if k != 'evidence'}], "'evidence' is a required"),
    ],
)
def test_config_errors(write_config, rows, message):
    with pytest.raises(ConfigError, match=message):
        write_config(rows)


def test_config_create(tmp_path):
    text = (CONFIG_DIR / '2.0.0.yaml').read_text()
    entry_ = (
        f'\n  - id: x\n    template: {T}\n    path: a.json\n    why: A reason for it.'
        '\n    create: true\n    remove: [A]'
    )
    (tmp_path / 'config.yaml').write_text(text.replace('\nedits:', f'\nedits:{entry_}', 1))
    with pytest.raises(ConfigError, match='nothing to remove'):
        load_config(tmp_path / 'config.yaml')
