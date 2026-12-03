"""TF1xx: file names."""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from dataclasses import replace

from ..naming import serialize
from .core import Context, check

ILLEGAL = re.compile(r'[^A-Za-z0-9._+/-]')
VERSION_LABEL = re.compile(r'^[vV][0-9]+')


@check('names')
def check_paths(ctx: Context):
    """TF115, TF116: characters and case collisions of every path."""
    by_case = defaultdict(list)
    for path in ctx.files:
        if ILLEGAL.search(path):
            ctx.report('TF116', path, f'Illegal characters: {sorted(set(ILLEGAL.findall(path)))}.')
        by_case[path.lower()].append(path)
    for paths in by_case.values():
        if len(paths) > 1:
            for path in paths:
                others = ', '.join(p for p in paths if p != path)
                ctx.report('TF115', path, f'Collides with {others}.')


@check('names')
def check_names(ctx: Context):
    """TF100-TF111, TF113, TF117: entities, values, suffixes and extensions."""
    rs = ctx.ruleset
    rank = {key: i for i, key in enumerate(rs.order)}
    extensions = rs.extensions
    for path, f in ctx.bids_files.items():
        if f.malformed:
            ctx.report(
                'TF100', path, f'Malformed parts: {", ".join(repr(t) for t in f.malformed)}.'
            )
        keys = list(f.entities)
        if keys[0] != 'tpl' or f.entities['tpl'] != ctx.tree.label:
            ctx.report('TF101', path, f'tpl-{f.entities.get("tpl")} in {ctx.tree.name}.')
        for key in f.duplicates:
            ctx.report('TF104', path, f'The entity {key} appears more than once.')

        unknown = [k for k in keys if k not in rs.entities]
        for key in unknown:
            ctx.report('TF102', path, f'Unknown entity {key}-{f.entities[key]}.')

        known = [k for k in keys if k in rank]
        if known != sorted(known, key=rank.__getitem__):
            ctx.report(
                'TF103',
                path,
                f'Entities in the order {"_".join(known)}.',
                suggestion=f'{f.dirname + "/" if f.dirname else ""}{serialize(f, list(rs.order))}',
            )

        for key, value in f.entities.items():
            entity = rs.entities.get(key)
            if entity is None:
                continue
            if not entity.valid(value):
                ctx.report('TF105', path, f'{key}-{value} is not a valid value for {key}.')
            if not entity.queryable(value):
                ctx.report(
                    'TF106',
                    path,
                    f'The client cannot query {entity.query}={value!r} '
                    f'(it reads {key} as {entity.client!r}).',
                )
        padded = {
            k: v.lstrip('0') or '0'
            for k, v in f.entities.items()
            if k in rs.entities and rs.entities[k].valid(v) and rs.entities[k].padded(v)
        }
        if padded:
            unpadded = replace(f, entities={**f.entities, **padded})
            ctx.report(
                'TF117',
                path,
                ', '.join(f'{k}-{f.entities[k]}' for k in padded) + '.',
                suggestion=f'{f.dirname + "/" if f.dirname else ""}'
                f'{serialize(unpadded, list(rs.order))}',
            )
        atlas = f.entities.get('atlas')
        if atlas and (not atlas[:1].isupper() or VERSION_LABEL.match(atlas)):
            ctx.report('TF113', path, f'atlas-{atlas}.')

        if f.suffix is None:
            ctx.report('TF108', path, 'No suffix.')
        elif f.suffix not in rs.suffixes:
            ctx.report('TF107', path, f'Unknown suffix {f.suffix!r}.')
        if ctx.legacy and (f.suffix, f.extension) in rs.legacy_pairs:
            pass
        elif f.extension not in extensions:
            ctx.report('TF109', path, f'Unknown extension {f.extension!r}.')
        elif f.suffix in rs.suffixes and f.extension not in rs.suffixes[f.suffix]['extensions']:
            ctx.report('TF110', path, f'{f.suffix} files cannot be {f.extension}.')

        for kind, required in rs.files.get('required', {}).items():
            if f.kind != kind or f.extension == '.json':
                continue
            missing = [e for e in required if e not in f.entities]
            if missing:
                ctx.report('TF111', path, f'Missing {", ".join(missing)}.')
        if f.kind == 'xfm' and not ({'from', 'to'} & set(f.entities)):
            ctx.report('TF111', path, 'A transform needs from or to.')


@check('names')
def check_renamed(ctx: Context):
    """TF112: files that are listed as old names in .renames.tsv."""
    data = ctx.tree.read_text('.renames.tsv')
    if not data:
        return
    present = set(ctx.files)
    for row in csv.DictReader(io.StringIO(data), delimiter='\t'):
        old = (row.get('old_path') or '').removeprefix(f'{ctx.tree.name}/')
        if old in present:
            new = row.get('new_path')
            what = {'n/a': 'Recorded as removed', 'purge': 'Recorded as purged'}
            ctx.report('TF112', old, f'{what.get(new, f"Renamed to {new}")}.')
