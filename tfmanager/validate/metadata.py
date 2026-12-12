"""TF3xx: template_description.json, JSON files and the README."""

from __future__ import annotations

import json
import re
from collections import defaultdict

from .. import uris
from .core import Context, check

DOI_FORMS = re.compile(r'^(doi:|https?://(dx\.)?doi\.org/|http://doi|10\.[0-9]{4,}/)', re.I)
LOCAL_PATH = re.compile(r'(^|[\s"\'(=])(/home/|/Users/|/mnt/|/media/|/scratch/|/tmp/|[A-Za-z]:\\)')
MIN_README_CHARS = 300


@check('names')
def check_json_syntax(ctx: Context):
    """TF300, TF302: JSON files parse; template_description.json exists."""
    if not ctx.tree.exists('template_description.json'):
        ctx.report('TF302', 'template_description.json', 'Missing.')
    for path in ctx.files:
        if not path.endswith('.json') or ctx.tree.is_annexed(path):
            continue
        data = ctx.tree.read_bytes(path)
        if data is None:
            continue
        try:
            json.loads(data)
        except ValueError as exc:
            ctx.report('TF300', path, str(exc))


def _code(error) -> str:
    """The TF code of a JSON Schema error (``x-tf-code`` of the failing schema)."""
    for candidate in [error, *(error.context or [])]:
        schema = candidate.schema if isinstance(candidate.schema, dict) else {}
        if 'x-tf-code' in schema:
            return schema['x-tf-code']
    return 'TF301'


@check('metadata')
def check_description(ctx: Context):
    """TF301, TF309-TF314: template_description.json against its schema."""
    from jsonschema import Draft202012Validator

    desc = ctx.description
    if desc is None:
        return
    schema = ctx.ruleset.description_schema
    validator = Draft202012Validator(schema)
    for error in sorted(validator.iter_errors(desc), key=lambda e: list(e.absolute_path)):
        where = '.'.join(str(p) for p in error.absolute_path) or '(root)'
        message = error.message if len(error.message) < 200 else error.message[:200] + '...'
        ctx.report(_code(error), 'template_description.json', f'{where}: {message}')

    for key in desc:
        if key not in schema['properties']:
            ctx.report('TF309', 'template_description.json', f'Unknown field {key!r}.')

    if desc.get('Identifier') not in (None, ctx.tree.label):
        ctx.report(
            'TF301',
            'template_description.json',
            f'Identifier {desc.get("Identifier")!r} does not match {ctx.tree.name}.',
        )

    for ref in desc.get('ReferencesAndLinks') or []:
        if (
            isinstance(ref, str)
            and DOI_FORMS.match(ref.strip())
            and not ref.startswith('https://doi.org/')
        ):
            doi = DOI_FORMS.sub('', ref.strip())
            doi = ref.strip() if doi == '' else doi
            if ref.strip().startswith('10.'):
                doi = ref.strip()
            ctx.report(
                'TF311',
                'template_description.json',
                f'{ref!r}.',
                suggestion=f'https://doi.org/{doi}',
            )

    rs = ctx.ruleset
    if desc.get('BIDSVersion') != rs.bids_version or desc.get('TemplateFlowVersion') != rs.version:
        ctx.report(
            'TF314',
            'template_description.json',
            f'BIDSVersion {desc.get("BIDSVersion")!r} and TemplateFlowVersion '
            f'{desc.get("TemplateFlowVersion")!r} (expected {rs.bids_version!r}, {rs.version!r}).',
        )


@check('metadata')
def check_local_paths(ctx: Context):
    """TF320: paths of the author's computer inside JSON files."""
    for path in ctx.files:
        if not path.endswith('.json') or ctx.tree.is_annexed(path):
            continue
        text = ctx.tree.read_text(path)
        if text and LOCAL_PATH.search(text):
            found = LOCAL_PATH.search(text).group(2)
            ctx.report('TF320', path, f'Contains a path starting with {found!r}.')


@check('metadata')
def check_entity_keys(ctx: Context):
    """TF321: sidecar keys that are entities, which the client indexes as metadata."""
    queried = {e.query for e in ctx.ruleset.entities.values()} | {'suffix', 'extension'}
    for path in ctx.files:
        if (
            not path.endswith('.json')
            or path == 'template_description.json'
            or ctx.tree.is_annexed(path)
        ):
            continue
        try:
            data = json.loads(ctx.tree.read_bytes(path) or b'')
        except ValueError:
            continue  # TF300
        if isinstance(data, dict) and (found := sorted(queried & set(data))):
            ctx.report('TF321', path, f'Keys that are entities: {", ".join(found)}.')


def _grid_keys(ctx: Context) -> tuple[set[str], dict[str, set[str]]]:
    """``res`` values of image files: all of them, and per cohort."""
    everywhere: set[str] = set()
    per_cohort: dict[str, set[str]] = defaultdict(set)
    for f in ctx.bids_files.values():
        res = f.entities.get('res')
        if res is None:
            continue
        everywhere.add(res)
        if 'cohort' in f.entities:
            per_cohort[f.entities['cohort']].add(res)
    return everywhere, per_cohort


@check('metadata')
def check_blocks(ctx: Context):
    """TF330, TF332: the res and cohort blocks against file names."""
    desc = ctx.description
    if desc is None:
        return
    used_res, res_by_cohort = _grid_keys(ctx)
    described = desc.get('res') or {}
    if not isinstance(described, dict):
        return
    described = set(described)
    for cohort in (desc.get('cohort') or {}).values():
        if isinstance(cohort, dict) and isinstance(cohort.get('res'), dict):
            described |= set(cohort['res'])
    if used_res - described:
        ctx.report(
            'TF330',
            'template_description.json',
            f'res-{{{", ".join(sorted(used_res - described))}}} used in file names '
            'but not described.',
        )
    if described - used_res:
        ctx.report(
            'TF330',
            'template_description.json',
            f'res {{{", ".join(sorted(described - used_res))}}} described '
            'but not used by any file.',
        )

    cohorts = desc.get('cohort') or {}
    if not isinstance(cohorts, dict):
        return
    used = {f.entities['cohort'] for f in ctx.bids_files.values() if 'cohort' in f.entities}
    if used ^ set(cohorts):
        ctx.report(
            'TF332',
            'template_description.json',
            f'Cohorts in file names: {sorted(used) or "none"}; '
            f'described: {sorted(cohorts) or "none"}.',
        )
    for key, cohort in cohorts.items():
        if not isinstance(cohort, dict) or not isinstance(cohort.get('res'), dict):
            continue
        extra = set(cohort['res']) - res_by_cohort.get(key, set())
        if extra:
            ctx.report(
                'TF330',
                'template_description.json',
                f'cohort.{key}.res describes {sorted(extra)}, unused by cohort-{key} files.',
            )


@check('metadata')
def check_padded_keys(ctx: Context):
    """TF117: zero-padded keys of the res and cohort blocks."""
    desc = ctx.description
    if desc is None:
        return
    cohorts = desc.get('cohort')
    blocks = {'res': desc.get('res'), 'cohort': cohorts}
    if isinstance(cohorts, dict):
        for key, cohort in cohorts.items():
            if isinstance(cohort, dict):
                blocks[f'cohort.{key}.res'] = cohort.get('res')
    for name, block in blocks.items():
        if not isinstance(block, dict):
            continue
        padded = sorted(k for k in block if len(k) > 1 and k.isdigit() and k.startswith('0'))
        if padded:
            ctx.report(
                'TF117',
                'template_description.json',
                f'{name} keys {", ".join(repr(k) for k in padded)}.',
            )


@check('metadata')
def check_tf_uris(ctx: Context):
    """TF342: TemplateFlow URIs of the Markdown pages are well formed (``check_archive``
    checks that they name files)."""
    for path in uris.pages(ctx.files):
        text = ctx.tree.read_text(path)
        for uri in uris.find(text or ''):
            problem = uri.problem()
            if problem:
                ctx.report('TF342', path, f'{uri}: {problem}.')


@check('metadata')
def check_readme(ctx: Context):
    """TF340, TF341: the methods summary."""
    text = ctx.tree.read_text('README.md')
    if text is None:
        ctx.report('TF340', 'README.md', 'Missing.')
    elif len(re.sub(r'\s+', ' ', re.sub(r'[#*_`>\[\]()-]', '', text)).strip()) < MIN_README_CHARS:
        ctx.report('TF341', 'README.md', f'Shorter than {MIN_README_CHARS} characters.')
