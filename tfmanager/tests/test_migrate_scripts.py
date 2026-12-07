"""The scripts of a template: kept as they are, with the old names they contain."""

from __future__ import annotations

from tfmanager.migrate.names import NamePlan
from tfmanager.migrate.scripts import Mention, scan_scripts
from tfmanager.migrate.snapshot import NA, Entry, Snapshot

T = 'tpl-Test'
OLD = f'{T}_res-01_T1w.nii.gz'
NEW = f'{T}_res-1_T1w.nii.gz'
GONE = f'cohort-1/{T}_cohort-1_atlas-X_dseg.tsv'
SCRIPT = (
    'import nibabel as nb\n'
    f"im = nb.load('{OLD}')  # read {OLD} again\n"
    f"tsv = 'cohort-1/{T}_cohort-1_atlas-X_dseg.tsv'\n"
    f"out = f'{T}_res-{{res:02d}}_T1w.nii.gz'  # built when it runs: not checked\n"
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
