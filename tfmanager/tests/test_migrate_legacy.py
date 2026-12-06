"""The legacy-skeleton gate (M301), as build-skeletons.py applies it."""

from __future__ import annotations

import zipfile

from tfmanager.migrate.legacy import check_gate, legacy_view, load_legacy_zip, previous_names
from tfmanager.migrate.snapshot import Entry, Snapshot


def test_merged_names():
    """R22: two old names point at one new file, and both stay in the legacy skeleton."""
    previous = {'res-01_desc-brain_probseg', 'res-01_label-brain_probseg', 'T1w'}
    rows = [('res-01_desc-brain_probseg', 'new'), ('res-01_label-brain_probseg', 'new')]
    assert legacy_view(['new', 'T1w'], rows, previous) == previous
    assert check_gate(['new', 'T1w'], rows, previous) == []


def test_targets():
    """A new name joins the legacy skeleton only if it was listed before."""
    rows = [('a', 'A'), ('b', 'B')]
    assert legacy_view(['A', 'B'], rows, {'a', 'b'}) == {'a', 'b'}
    assert legacy_view(['A', 'B'], rows, {'a', 'b', 'B'}) == {'a', 'b', 'B'}
    # Rows of names the previous skeleton did not list bring nothing back
    assert legacy_view(['A'], [('x', 'A'), ('y', 'n/a')], set()) == {'A'}
    # Names only TemplateFlow 2.0 clients list stay out
    assert legacy_view(['docs/a.md', 'tpl-X_atlases.tsv', 'c'], [], set()) == {'c'}


def test_gate():
    previous = {'renamed', 'removed', 'purged', 'dropped'}
    rows = [('renamed', 'new'), ('removed', 'n/a'), ('purged', 'purge')]
    found = check_gate(['new'], rows, previous)
    assert [(f.code, f.path, f.blocking) for f in found] == [('M301', 'dropped', True)]


def test_previous_names():
    """Without the legacy zip, every name the skeleton may list: files and old paths."""
    entries = {p: Entry(1, 'md5', b'x') for p in ('new', 'kept', 'docs/a.md')}
    rows = (('old', 'new'), ('gone', 'n/a'), ('purged', 'purge'))
    assert previous_names(Snapshot('tpl-X', entries, rows)) == {'new', 'kept', 'old', 'gone'}


def test_previous_names_targets():
    """A row written after its rename: the skeleton lists the target, and the gate checks it."""
    entries = {p: Entry(1, 'md5', b'x') for p in ('T', 'U')}
    previous = previous_names(Snapshot('tpl-X', entries, (('O', 'T'),)))
    assert previous >= {'T', 'U'}  # what the legacy zip lists
    # T leaves without a row of its own: the build would stop, and the gate blocks
    assert [f.path for f in check_gate(['U'], [('O', 'n/a')], previous)] == ['T']
    # T renamed, merged or removed with its row: nothing vanishes
    for files, rows in (
        (['T2', 'U'], [('O', 'T2'), ('T', 'T2')]),
        (['U'], [('O', 'U'), ('T', 'U')]),
        (['U'], [('O', 'n/a'), ('T', 'n/a')]),
    ):
        assert check_gate(files, rows, previous) == []
        assert check_gate(files, rows, {'T', 'U'}) == []


def test_load_legacy_zip(tmp_path):
    path = tmp_path / 'skel.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        for member in ('tpl-A/', 'tpl-A/a.json', 'tpl-A/sub/b.tsv', 'tpl-A/.renames.tsv'):
            archive.writestr(member, b'')
        archive.writestr('tpl-B/c', b'')
    assert load_legacy_zip(path) == {'tpl-A': {'a.json', 'sub/b.tsv'}, 'tpl-B': {'c'}}
