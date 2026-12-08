"""The scripts of a template: kept as they are, with the old names they contain or build."""

from __future__ import annotations

from tfmanager.migrate import report
from tfmanager.migrate.names import NamePlan
from tfmanager.migrate.scripts import PATTERN, PIECE, Mention, scan_scripts
from tfmanager.migrate.snapshot import NA, Entry, Snapshot

T = 'tpl-Test'
OLD = f'{T}_res-01_T1w.nii.gz'
NEW = f'{T}_res-1_T1w.nii.gz'
GONE = f'cohort-1/{T}_cohort-1_atlas-X_dseg.tsv'
SCRIPT = (
    'import nibabel as nb\n'
    f"im = nb.load('{OLD}')  # read {OLD} again\n"
    f"tsv = 'cohort-1/{T}_cohort-1_atlas-X_dseg.tsv'\n"
    f"out = f'{T}_res-{{res:02d}}_T1w.nii.gz'  # matches the new name too: not listed\n"
    f"keep = '{OLD}.bak', 'x{OLD}'\n"
)


def _text(data: str) -> Entry:
    return Entry(size=len(data), md5=None, content=data.encode())


def _snapshot(scripts: dict[str, Entry]) -> Snapshot:
    entries = {
        OLD: Entry(size=10, md5='a' * 32),
        GONE: _text('index\tname\n1\tA\n'),
        'scripts/README': _text('Scripts of the 1.x files\n'),
        **scripts,
    }
    return Snapshot(T, entries)


def test_scan():
    names = NamePlan(T, renames={OLD: NEW}, removed={GONE: 'removed'})
    snapshot = _snapshot(
        {
            'scripts/make.py': _text(SCRIPT),
            'scripts/data/big.mat': Entry(size=10**6, md5='b' * 32),
        }
    )
    assert scan_scripts(snapshot, names) == {
        'scripts/README': [],
        'scripts/data/big.mat': None,
        'scripts/make.py': [
            Mention(2, OLD, NEW),
            Mention(3, GONE.split('/')[-1], NA),
            # Other names that contain the old name: a piece of it
            Mention(5, 'res-01', 'res-1', PIECE, ((OLD, NEW),)),
        ],
    }


def test_deleted():
    """Files the content plan deletes (stale generated files) count as removed."""
    snapshot = _snapshot({'scripts/make.sh': _text(f'cat {GONE}\n')})
    names = NamePlan(T)
    assert scan_scripts(snapshot, names, deleted={GONE}) == {
        'scripts/README': [],
        'scripts/make.sh': [Mention(1, GONE.split('/')[-1], NA)],
    }


def test_none():
    """Without scripts/, nothing; a script that names no changed file has no mentions."""
    names = NamePlan(T, renames={OLD: NEW})
    assert scan_scripts(Snapshot(T, {OLD: Entry(10, 'a' * 32)}), names) == {}
    assert scan_scripts(_snapshot({}), NamePlan(T)) == {'scripts/README': []}


S100, S200 = (f'{T}_atlas-S_desc-{n}Parcels7Networks_dseg.tsv' for n in (100, 200))
N100, N200 = (f'{T}_atlas-S_seg-7n_scale-{n}_dseg.tsv' for n in (100, 200))
V3, OSEN = f'{T}_atlas-v3_dseg.nii.gz', f'{T}_atlas-Osen2019_dseg.nii.gz'
EYE2, EYE3 = f'{T}_res-2_desc-eye_mask.nii.gz', f'{T}_res-3_desc-eye_mask.nii.gz'
STACK = f'{T}_res-2_atlas-C_dseg.nii.gz'
BUILT = (
    f"out = f'{T}_atlas-S_desc-{{d}}_dseg.tsv'\n"  # 1: builds both old Schaefer tables
    f"tables = glob('{T}_*_dseg.tsv')\n"  # 2: matches the new names too
    f"stack = '{T}_res-*_atlas-C_dseg.nii.gz'\n"  # 3: only the removed stack
    f"levels = '{T}_res-*_atlas-C_*.nii.gz'\n"  # 4: the kept levels too
    f'cp "$OUT/{T}_atlas-S_desc-${{d}}_dseg.tsv" .\n'  # 5: shell
    '# desc-100Parcels7Networks: 100 parcels\n'  # 6: a piece no new name has
    "img = nb.load('WHS_atlas-v3_dseg.nii.gz')\n"  # 7: a piece the renames change
    f"one = f'{T}_atlas-v3_{{suffix}}.nii.gz'\n"  # 8: the piece is part of the pattern
    "keep = 'res-2', 'eye_mask'\n"  # 9: res-2 is still in a name
)


def test_built():
    """Names with placeholders that match old names, and pieces of old names."""
    entries = {
        p: Entry(size=10, md5='a' * 32)
        for p in (S100, S200, V3, EYE2, STACK, f'{T}_res-2_T1w.nii.gz')
    }
    entries |= {
        f'{T}_res-2_atlas-C_scale-1_dseg.nii.gz': Entry(size=10, md5='a' * 32),
        'scripts/make.py': _text(BUILT),
    }
    names = NamePlan(
        T,
        renames={S100: N100, S200: N200, V3: OSEN, EYE2: EYE3},
        removed={STACK: 'removed'},
    )
    assert scan_scripts(Snapshot(T, entries), names)['scripts/make.py'] == [
        Mention(1, f'{T}_atlas-S_desc-{{d}}_dseg.tsv', '', PATTERN, ((S100, N100), (S200, N200))),
        Mention(3, f'{T}_res-*_atlas-C_dseg.nii.gz', '', PATTERN, ((STACK, NA),)),
        Mention(5, f'{T}_atlas-S_desc-${{d}}_dseg.tsv', '', PATTERN, ((S100, N100), (S200, N200))),
        Mention(6, 'desc-100Parcels7Networks', NA, PIECE, ((S100, N100),)),
        Mention(7, 'atlas-v3', 'atlas-Osen2019', PIECE, ((V3, OSEN),)),
        Mention(8, f'{T}_atlas-v3_{{suffix}}.nii.gz', '', PATTERN, ((V3, OSEN),)),
    ]


def test_table():
    """plan.md and pr.md: a name, a pattern, and pieces renamed or dropped."""
    mentions = [
        Mention(1, OLD, NEW),
        Mention(2, f'{T}_atlas-S_desc-{{d}}_dseg.tsv', '', PATTERN, ((S100, N100), (S200, N200))),
        Mention(3, f'{T}_res-*_atlas-C_dseg.nii.gz', '', PATTERN, ((STACK, NA),)),
        Mention(4, 'atlas-v3', 'atlas-Osen2019', PIECE, ((V3, OSEN),)),
        Mention(5, 'desc-100Parcels7Networks', NA, PIECE, ((S100, N100),)),
        Mention(6, 'atlas-v3', f'atlas-Osen2019 or {NA}', PIECE, ((V3, OSEN),)),
    ]
    doc = {
        'scripts': [
            {
                'path': 'scripts/make.py',
                'read': True,
                'names': [report._mention(m) for m in mentions],
            }
        ]
    }
    assert doc['scripts'][0]['names'][0] == {'line': 1, 'old': OLD, 'new': NEW}
    assert doc['scripts'][0]['names'][1]['kind'] == PATTERN
    cell = report._scripts(doc).split('| `scripts/make.py` | ')[1].split(' |\n')[0]
    assert cell.split('<br>') == [
        f'l.1 `{OLD}` → `{NEW}`',
        f'l.2 builds 2 old names, e.g. `{S100}` → `{N100}`',
        f'l.3 builds 1 old name: `{STACK}` → removed (n/a row)',
        'l.4 `atlas-v3` (renamed to `atlas-Osen2019`)',
        f'l.5 `desc-100Parcels7Networks` (in no new name; e.g. `{S100}` → `{N100}`)',
        'l.6 `atlas-v3` (renamed to `atlas-Osen2019`, or dropped)',
    ]
