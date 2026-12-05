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
    entries = {p: Entry(1, 'md5', b'x') for p in ('new', 'kept', 'docs/a.md')}
    rows = (('old', 'new'), ('gone', 'n/a'), ('purged', 'purge'))
    assert previous_names(Snapshot('tpl-X', entries, rows)) == {'kept', 'old', 'gone'}


def test_load_legacy_zip(tmp_path):
    path = tmp_path / 'skel.zip'
    with zipfile.ZipFile(path, 'w') as archive:
        for member in ('tpl-A/', 'tpl-A/a.json', 'tpl-A/sub/b.tsv', 'tpl-A/.renames.tsv'):
            archive.writestr(member, b'')
        archive.writestr('tpl-B/c', b'')
    assert load_legacy_zip(path) == {'tpl-A': {'a.json', 'sub/b.tsv'}, 'tpl-B': {'c'}}
