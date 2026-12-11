"""T07: licenses from the cited table of the config, and the checks of that table."""

import hashlib
import json
from dataclasses import replace
from importlib.resources import files

import pytest
import yaml

from tfmanager.migrate.config import (
    CONFIG_DIR,
    ConfigError,
    License,
    LicenseText,
    load_config,
)
from tfmanager.migrate.findings import CODES
from tfmanager.migrate.licensing import changes_item
from tfmanager.migrate.snapshot import Snapshot
from tfmanager.tests.test_migrate_content import CONFIG, DESC, README, T, plan, template, written

OWN = CONFIG.licenses[0]
MIT = 'Copyright (c) 2016 Someone\n\nPermission is hereby granted, free of charge.\n'
MIT_TEXT = LicenseText(
    license='MIT',
    file='MIT.txt',
    sha256=hashlib.sha256(MIT.encode()).hexdigest(),
    url='https://example.org/mit',
    why='The upstream text.',
    text=MIT,
)


def entry(id_, license, **fields) -> License:
    return License(
        id=id_,
        template=T,
        license=license,
        basis='upstream',
        url='https://example.org/x',
        why='Its upstream says so.',
        retrieved='2027-01-01',
        quote='Under these terms.',
        **fields,
    )


def config(*entries, own=OWN):
    return replace(CONFIG, licenses=(own, *entries), license_texts=(MIT_TEXT,))


def codes(p):
    """The findings of T07."""
    return sorted((f.code, f.path) for f in p.findings if f.code in ('M108', 'M203', 'M211'))


def again(p, snap, cfg):
    """Plan the result of ``p`` again."""
    return plan(Snapshot(T, p.entries(snap), tuple(p.fragment)), config=cfg)


def test_write():
    """``write``: the license's text after the header; the License follows the entry."""
    desc = {**DESC, 'License': 'CC-by-nc-sa-4.0 International'}
    snap = template({f'{T}_res-1_T1w.nii.gz': None, 'LICENSE': 'Old terms.\n'}, desc)
    cfg = config(own=replace(OWN, license='CC-BY-4.0', license_file='write'))
    p = plan(snap, config=cfg)
    bundled = (files('tfmanager') / 'data' / 'CC-BY.LICENSE').read_text()
    assert p.content.files['LICENSE'].decode() == (
        f'SPDX-License-Identifier: CC-BY-4.0\n\n{bundled.rstrip()}\n'
    )
    assert written(p, 'template_description.json')['License'] == 'CC-BY-4.0'
    assert p.content.transforms['LICENSE'] == ('T07',)
    assert codes(p) == []
    assert again(p, snap, cfg).content.writes == {}


def test_keep():
    """``keep``: the text the template has, after the replace edits, with its header."""
    license = 'Copyright (C) 1993-2019 Someone.\nPermission is granted.\n'
    snap = template({f'{T}_res-1_T1w.nii.gz': None, 'LICENSE': license})
    cfg = config(own=replace(OWN, replace=(('1993-2019', '1993-2004'),)))
    p = plan(snap, config=cfg)
    assert p.content.files['LICENSE'] == (
        b'SPDX-License-Identifier: CC0-1.0\n\n'
        b'Copyright (C) 1993-2004 Someone.\nPermission is granted.\n'
    )
    assert codes(p) == []
    # Done already: nothing to write, no finding
    assert again(p, snap, cfg).content.writes == {}
    assert codes(again(p, snap, cfg)) == []
    # A header that disagrees is replaced
    snap = template({'LICENSE': 'SPDX-License-Identifier: MIT\n\nPermission is granted.\n'})
    p = plan(snap, config=config())
    assert p.content.files['LICENSE'] == (
        b'SPDX-License-Identifier: CC0-1.0\n\nPermission is granted.\n'
    )
    # An edit that matches nothing; no LICENSE to keep
    cfg = config(own=replace(OWN, replace=(('1990', '1991'),)))
    assert codes(plan(template({'LICENSE': 'Terms.\n'}), config=cfg)) == [
        ('M108', 'licenses/Test')
    ]
    entries = {k: v for k, v in template({}).entries.items() if k != 'LICENSE'}
    assert codes(plan(Snapshot(T, entries), config=config())) == [('M108', 'licenses/Test')]


def test_no_entry():
    """A template without license entry keeps its License and LICENSE (M203)."""
    desc = {**DESC, 'License': 'CC-BY'}
    snap = template({'LICENSE': 'Terms.\n', 'README.md': README}, desc)
    p = plan(snap, config=replace(CONFIG, licenses=()))
    assert codes(p) == [('M203', 'template_description.json')]
    assert 'LICENSE' not in p.content.writes
    assert written(p, 'template_description.json')['License'] == 'CC-BY'


def test_sidecars():
    """Sidecars that say License follow their atlas; other licenses get their text."""
    snap = template(
        {
            f'{T}_atlas-A_res-1_dseg.nii.gz': None,
            f'{T}_atlas-A_dseg.json': json.dumps({'Name': 'A', 'License': 'See LICENSE file'}),
            f'{T}_atlas-B_res-1_dseg.nii.gz': None,
            f'{T}_atlas-B_dseg.json': json.dumps({'License': 'LicenseRef-Other'}),
            f'{T}_atlas-C_res-1_dseg.nii.gz': None,
        }
    )
    cfg = config(entry('A', 'MIT', atlas='A'), entry('C', 'CC0-1.0', atlas='C'))
    p = plan(snap, config=cfg)
    assert written(p, f'{T}_atlas-A_dseg.json') == {'Name': 'A', 'License': 'MIT'}
    assert written(p, f'{T}_atlas-B_dseg.json') == {'License': 'LicenseRef-Other'}
    assert p.content.files['docs/licenses/MIT.txt'] == MIT.encode()
    assert codes(p) == [
        ('M203', f'{T}_atlas-B_dseg.json'),
        ('M211', 'docs/licenses/LicenseRef-Other.txt'),
    ]
    assert not CODES['M203'][0] and CODES['M211'][0]
    # An entry for an atlas the template does not have
    cfg = config(entry('D', 'MIT', atlas='D'))
    assert codes(plan(template({}), config=cfg)) == [('M108', 'licenses/D')]


def test_atlases_table():
    """The rows of the atlases table take their atlas's license, and so do its descriptions."""
    path = f'{T}_atlases.tsv'
    files = {
        f'{T}_atlas-A_res-1_dseg.nii.gz': None,
        f'{T}_atlas-B_res-1_dseg.nii.gz': None,
        path: 'atlas_id\tname\tlicense\natlas-A\tA\tCC-BY-4.0\natlas-B\tB\tCC0-1.0\n',
    }
    snap, cfg = template(files), config(entry('A', 'MIT', atlas='A'))
    p = plan(snap, config=cfg)
    assert p.content.files[path] == (
        b'atlas_id\tname\tlicense\natlas-A\tA\tMIT\natlas-B\tB\tCC0-1.0\n'
    )
    assert p.content.transforms[path] == ('T07',)
    assert written(p, 'atlas-A_description.json')['License'] == 'MIT'
    assert p.content.files['docs/licenses/MIT.txt'] == MIT.encode()
    assert 'docs/licenses/CC-BY-4.0.txt' not in p.content.files
    before = {k: e.content for k, e in snap.entries.items()}
    item = changes_item(cfg, T, before, p.content.files, p.content.transforms, 'CC0-1.0')
    assert item == (f'Licenses: License of 1 atlas in {path}; docs/licenses/ has the text of MIT.')
    assert again(p, snap, cfg).content.writes == {}
    # The Archive holds the texts of SPDX-listed licenses that name no holder
    cfg_sa = config(entry('A', 'CC-BY-SA-4.0', atlas='A'))
    p_sa = plan(snap, config=cfg_sa)
    assert written(p_sa, 'atlas-A_description.json')['License'] == 'CC-BY-SA-4.0'
    assert not any(k.startswith('docs/licenses/') for k in p_sa.content.files)
    # A table without a license column gets one, after atlas_id and name
    files[path] = 'atlas_id\tname\natlas-A\tA\natlas-B\tB\n'
    p = plan(template(files), config=cfg)
    assert p.content.files[path] == b'atlas_id\tname\tlicense\natlas-A\tA\tMIT\natlas-B\tB\tn/a\n'


def test_files():
    """A subset of files declares its license in one sidecar per directory and suffix."""
    spheres = [f'{T}_hemi-{h}_den-10k_desc-x_sphere.surf.gii' for h in 'LR']
    others = [f'{T}_hemi-L_den-10k_sphere.surf.gii', f'{T}_res-1_desc-x_T1w.nii.gz']
    snap = template(dict.fromkeys(spheres + others))
    cfg = config(entry('X', 'MIT', files={'desc': 'x', 'den': '10k'}, count=2))
    p = plan(snap, config=cfg)
    assert written(p, f'{T}_den-10k_desc-x_sphere.json') == {'License': 'MIT'}
    assert p.content.files['docs/licenses/MIT.txt'] == MIT.encode()
    assert codes(p) == []
    assert again(p, snap, cfg).content.writes == {}
    # Not as many files as the entry says
    cfg = config(entry('X', 'MIT', files={'desc': 'x'}, count=2))
    assert codes(plan(snap, config=cfg)) == [('M108', 'licenses/X')]
    # A sidecar for the root files would also reach the cohort's: one sidecar per file
    cohort = f'cohort-1/{T}_cohort-1_hemi-L_den-10k_desc-x_sphere.surf.gii'
    snap = template(dict.fromkeys([*spheres, cohort]))
    cfg = config(entry('X', 'MIT', files={'desc': 'x'}, count=3))
    p = plan(snap, config=cfg)
    assert sorted(path for path in p.content.writes if path.endswith('.json')) == [
        f'cohort-1/{T}_cohort-1_hemi-L_den-10k_desc-x_sphere.json',
        'template_description.json',
        f'{T}_hemi-L_den-10k_desc-x_sphere.json',
        f'{T}_hemi-R_den-10k_desc-x_sphere.json',
    ]


@pytest.fixture
def write_config(tmp_path):
    """A config: the head of 2.0.0.yaml and a licenses section; MIT.txt under licenses/."""
    head = (CONFIG_DIR / '2.0.0.yaml').read_text().split('\natlas_labels:')[0]
    (tmp_path / 'licenses').mkdir()
    (tmp_path / 'licenses' / 'MIT.txt').write_text(MIT)

    def write(section):
        path = tmp_path / 'c.yaml'
        path.write_text(head + '\n' + yaml.safe_dump({'licenses': section}))
        return load_config(path)

    return write


TEXT = {
    'license': 'MIT',
    'file': 'MIT.txt',
    'sha256': MIT_TEXT.sha256,
    'url': 'https://example.org/mit',
    'why': 'The upstream text.',
}
ROW = {
    'id': 'A',
    'template': T,
    'license': 'MIT',
    'basis': 'upstream',
    'url': 'https://example.org/a',
    'quote': 'Under the MIT license.',
    'retrieved': '2027-01-01',
    'why': 'Its upstream says so.',
    'license_file': 'write',
}
ATLAS = {k: v for k, v in ROW.items() if k != 'license_file'}


def test_config(write_config):
    config = write_config({'texts': [TEXT], 'table': [ROW]})
    assert config.license_text('MIT') == MIT
    assert config.license_text('CC0-1.0').startswith('CC0 1.0 Universal')
    assert config.license_text('LicenseRef-X') is None
    assert [e.scope for e in config.licenses_for(T)] == ['template']


@pytest.mark.parametrize(
    ('section', 'message'),
    [
        ({'texts': [{**TEXT, 'sha256': '0' * 64}]}, 'does not match its sha256'),
        ({'texts': [{**TEXT, 'file': 'GPL.txt'}]}, 'no file licenses/GPL.txt'),
        ({'texts': [TEXT, TEXT]}, 'listed twice'),
        ({'texts': [{**TEXT, 'license': 'mit'}]}, 'not a canonical SPDX'),
        ({'texts': [TEXT], 'table': [{**ROW, 'license': 'CC-BY-4'}]}, 'not a canonical SPDX'),
        ({'table': [ROW]}, 'no text for MIT'),
        ({'texts': [TEXT], 'table': [{**ATLAS, 'basis': 'derived', 'quote': ''}]}, 'quote'),
        ({'texts': [TEXT], 'table': [{**ROW, 'atlas': 'A'}]}, 'license_file is for'),
        ({'texts': [TEXT], 'table': [{**ROW, 'files': {'desc': 'x'}}]}, 'count is for'),
        (
            {'texts': [TEXT], 'table': [{**ATLAS, 'files': {'bogus': 'x'}, 'count': 1}]},
            'unknown entities bogus',
        ),
        (
            {'texts': [TEXT], 'table': [{**ROW, 'replace': [{'old': 'a', 'new': 'b'}]}]},
            'replace edits a kept LICENSE',
        ),
        ({'texts': [TEXT], 'table': [ROW, {**ROW, 'url': 'https://b.org'}]}, 'used twice'),
        ({'texts': [TEXT], 'table': [ROW, {**ROW, 'id': 'B'}]}, 'a second entry'),
        (
            {
                'table': [
                    {**ROW, 'license': 'CC0-1.0'},
                    {**ATLAS, 'id': 'B', 'atlas': 'A', 'license': 'LicenseRef-X'},
                ]
            },
            'no text for LicenseRef-X',
        ),
    ],
)
def test_config_errors(write_config, section, message):
    with pytest.raises(ConfigError, match=message):
        write_config(section)


def test_bundled_texts():
    """The license texts of the config are the files it cites (sha256 checked at load)."""
    config = load_config()
    assert {t.license for t in config.license_texts} >= {'GPL-2.0-or-later', 'MIT'}
    for item in config.license_texts:
        data = (CONFIG_DIR / 'licenses' / item.file).read_bytes()
        assert hashlib.sha256(data).hexdigest() == item.sha256
        assert item.text == data.decode()
    # Every template has its entry; every entry cites its evidence
    own = [e for e in config.licenses if e.scope == 'template']
    assert len(own) == len({e.template for e in config.licenses}) == 30
    assert all(e.evidence for e in config.licenses)


def test_changes():
    """The entry of CHANGES has an item on the licenses."""
    desc = {**DESC, 'License': 'CC0'}
    files = {
        f'{T}_res-1_T1w.nii.gz': None,
        f'{T}_res-1_desc-x_T1w.nii.gz': None,
        f'{T}_res-1_desc-x_T1w.json': json.dumps({'License': 'See LICENSE file'}),
        'LICENSE': 'No rights reserved.\n',
        'README.md': README,
    }
    cfg = config(entry('X', 'MIT', files={'desc': 'x'}, count=1))
    p = plan(template(files, desc), config=cfg)
    assert p.content.flip
    text = p.content.files['CHANGES'].decode()
    assert (
        "  - Licenses: License CC0-1.0 (was 'CC0'); LICENSE starts with its\n"
        '    SPDX-License-Identifier line; License of 1 JSON sidecar; docs/licenses/ has the\n'
        '    text of MIT.\n'
    ) in text
    assert 'New files: ' not in text and 'License as' not in text
