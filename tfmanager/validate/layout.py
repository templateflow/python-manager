"""TF2xx: layout of the template directory."""

from __future__ import annotations

import re

from .core import Context, check


@check('names')
def check_layout(ctx: Context):
    """TF201-TF203: directories, cohort folders and files outside the layout."""
    spec = ctx.ruleset.files
    directories = {re.compile(k): re.compile(v['files']) for k, v in spec['directories'].items()}
    root_files = set(spec['root_files'])
    root_patterns = [re.compile(p) for p in spec.get('root_patterns', {})]
    reported_dirs = set()

    for path, f in ctx.parsed.items():
        dirname, _, basename = path.rpartition('/')
        if not dirname:
            if (
                f.is_bids
                or basename in root_files
                or any(p.match(basename) for p in root_patterns)
            ):
                continue
            ctx.report(
                'TF203',
                path,
                'Not part of the template layout.',
                suggestion=_suggest(ctx, basename),
            )
            continue

        allowed = next((files for d, files in directories.items() if d.match(dirname)), None)
        if allowed is None:
            top = dirname.split('/')[0]
            if top not in reported_dirs:
                reported_dirs.add(top)
                ctx.report('TF201', f'{top}/', f'Unexpected directory {top}/.')
            continue
        if not allowed.match(basename):
            ctx.report('TF203', path, f'Not expected in {dirname}/.')

        cohort_dir = re.match(r'^cohort-([0-9]+)$', dirname)
        if cohort_dir and f.is_bids and f.entities.get('cohort') != cohort_dir.group(1):
            ctx.report(
                'TF202', path, f'In {dirname}/ but named cohort-{f.entities.get("cohort")}.'
            )

    for path, f in ctx.bids_files.items():
        cohort = f.entities.get('cohort')
        if cohort and f.dirname != f'cohort-{cohort}':
            ctx.report('TF202', path, f'Named cohort-{cohort} but not in cohort-{cohort}/.')


def _suggest(ctx: Context, basename: str) -> str | None:
    if basename == 'template_sample.tsv':
        return f'{ctx.tree.name}_participants.tsv'
    if basename in ('README', 'README.txt', 'README.rst'):
        return 'README.md'
    if basename in ('LICENCE', 'COPYING', 'LICENSE.txt', 'LICENSE.md'):
        return 'LICENSE'
    return None
