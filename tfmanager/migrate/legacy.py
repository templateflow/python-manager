"""The legacy-skeleton gate (M301): released clients keep every name they know.

The superdataset builds the legacy skeleton (``templateflow-skel.zip``, read by clients
25.x and older) from the templates and their ``.renames.tsv`` (``legacy_tree`` in its
``.github/scripts/build-skeletons.py``), and stops when a file of the previous legacy
skeleton would vanish (``check_gate``). A plan's result is checked with the same rule, so
that a plan that would stop the build is caught before it is applied:

* the legacy view lists the template's files, except those only TemplateFlow 2.0 clients
  know (:data:`~tfmanager.migrate.names.V2_ONLY`);
* each row whose old path the previous skeleton listed brings that name back: an ``n/a``
  row with the file's last bytes, a rename row with its target's. Several old names may
  share a target (a copy merged into it), and the target is listed only if the previous
  skeleton listed it;
* every file of the previous skeleton must be in the view, unless a row purges it.

The previous skeleton's names come from the legacy zip (``tfmgr migrate plan
--legacy-skeleton``). Without it, :func:`previous_names` infers them from the template:
its files, without the targets of its rename rows (new names, which the legacy skeleton
did not list before), plus the old paths its rows keep. The inference misses a target
that the legacy skeleton did list (a copy merged into a file that kept its name): only
the zip is exact.
"""

from __future__ import annotations

import os
import zipfile
from collections.abc import Collection, Iterable

from ..tree import visible
from .findings import Finding
from .names import V2_ONLY
from .snapshot import NA, Snapshot

PURGE = 'purge'


def previous_names(snapshot: Snapshot) -> set[str]:
    """The names the legacy skeleton lists for a template, inferred from its rows."""
    targets = {new for _, new in snapshot.rows if new not in (NA, PURGE)}
    files = {p for p in snapshot.entries if not any(r.match(p) for r in V2_ONLY)}
    return (files - targets) | {old for old, new in snapshot.rows if new != PURGE}


def load_legacy_zip(path: str | os.PathLike) -> dict[str, set[str]]:
    """The file names of a legacy skeleton zip, by template (relative to the template)."""
    out: dict[str, set[str]] = {}
    with zipfile.ZipFile(path) as archive:
        for member in archive.namelist():
            name, _, rel = member.partition('/')
            if rel and not member.endswith('/') and visible([rel]):
                out.setdefault(name, set()).add(rel)
    return out


def legacy_view(
    files: Iterable[str], rows: Iterable[tuple[str, str]], previous: Collection[str]
) -> set[str]:
    """The names the legacy skeleton lists after a change (``files``: visible files).

    >>> sorted(legacy_view(['b', 'c'], [('a', 'b'), ('d', 'b'), ('e', 'n/a')], {'a', 'd', 'e'}))
    ['a', 'c', 'd', 'e']
    """
    targets = {p for p in files if not any(r.match(p) for r in V2_ONLY)}
    view, given = set(targets), set()
    for old, new in rows:
        if new == PURGE or old not in previous:
            continue
        if new == NA:
            view.add(old)
        elif new in targets:
            view.add(old)
            if new not in previous:
                given.add(new)
    return view - given


def check_gate(
    files: Iterable[str], rows: Iterable[tuple[str, str]], previous: Collection[str]
) -> list[Finding]:
    """M301 for each name of the previous legacy skeleton that the result would drop."""
    rows = list(rows)
    view = legacy_view(files, rows, previous)
    purged = {old for old, new in rows if new == PURGE}
    return [
        Finding(
            'M301',
            path,
            f'{path} is in the legacy skeleton, and would vanish from it: the superdataset '
            'stops building the skeletons.',
        )
        for path in sorted(set(previous) - view - purged, key=str.encode)
    ]
