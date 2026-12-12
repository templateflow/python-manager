"""TF5xx: licenses."""

from __future__ import annotations

from .. import licenses
from .core import Context, check

LICENSES_DIR = 'docs/licenses/'


#: Licenses on the SPDX License List whose text carries the copyright holder's notice, which
#: copies must keep: their texts stay with the template, as those of LicenseRef licenses do
NOTICE_LICENSES = frozenset(
    {'0BSD', 'BSD-2-Clause', 'BSD-3-Clause', 'BSD-3-Clause-Clear', 'BSD-4-Clause', 'ISC', 'MIT'}
    | {'MIT-0', 'NCSA', 'X11', 'Zlib'}
)


def is_global(key: str) -> bool:
    """Whether the text of a license is the Archive's (``tf::docs/licenses/<id>.txt``).

    Those of licenses on the SPDX License List are, unless the text names its copyright holder
    (:data:`NOTICE_LICENSES`); a template holds the texts of the others (``LicenseRef-`` and
    holder notices) in its own ``docs/licenses/``.

    >>> is_global('CC-BY-4.0'), is_global('MIT'), is_global('LicenseRef-HCPpipelines')
    (True, False, False)
    """
    return not key.startswith(('LicenseRef-', 'DocumentRef-')) and key not in NOTICE_LICENSES


def report_expression(
    ctx: Context, path: str, expression, code_invalid: str = 'TF502'
) -> licenses.LicenseCheck | None:
    """Report problems of an SPDX expression; return the check if it is usable."""
    if not isinstance(expression, str):
        ctx.report(code_invalid, path, f'License {expression!r} is not a string.')
        return None
    result = licenses.check(expression)
    if result.error:
        ctx.report(code_invalid, path, f'License {expression!r}: {result.error}')
        return None
    if result.invalid:
        hints = {k: licenses.suggest(k) for k in result.invalid}
        shown = ', '.join(
            f'{k!r}' + (f' (did you mean {v}?)' if v else '') for k, v in hints.items()
        )
        suggestion = None
        if all(hints.values()) and len(hints) == 1:
            suggestion = next(iter(hints.values()))
        ctx.report(code_invalid, path, f'Not SPDX identifiers: {shown}.', suggestion=suggestion)
        return None
    for old, new in result.deprecated.items():
        ctx.report('TF503', path, f'{old} is deprecated.', suggestion=new)
    for key in result.software_only:
        ctx.report('TF508', path, f'{key}.')
    return result


def sidecar_licenses(ctx: Context) -> dict[str, str]:
    """``License`` of JSON sidecars of files (not template_description.json)."""
    found = {}
    for path, f in ctx.bids_files.items():
        if f.extension != '.json' or ctx.tree.is_annexed(path):
            continue
        data = ctx.json(path)
        if isinstance(data, dict) and 'License' in data:
            found[path] = data['License']
    return found


def part_licenses(ctx: Context) -> set[str]:
    """Identifiers of the licenses that parts of the template use (JSON sidecars, rows of the
    atlases table) and its own License does not include; malformed expressions give none."""

    def ids(value) -> set[str]:
        result = licenses.check(value) if isinstance(value, str) else None
        return set(result.identifiers) if result is not None and result.valid else set()

    used: set[str] = set()
    for value in sidecar_licenses(ctx).values():
        used |= ids(value)
    from .atlases import atlas_table

    table = atlas_table(ctx)
    if table is not None and 'license' in table.columns:
        for value in table.column('license'):
            used |= ids(value)
    return used - ids((ctx.description or {}).get('License'))


@check('metadata')
def check_licenses(ctx: Context):
    """TF501-TF508: the template's license, LICENSE, and licenses of parts of it."""
    desc = ctx.description or {}
    template_ids: set[str] = set()
    expression = desc.get('License')
    if expression is None:
        if ctx.description is not None:
            ctx.report('TF501', 'template_description.json', 'No License.')
    else:
        result = report_expression(ctx, 'template_description.json', expression)
        if result:
            template_ids = set(result.identifiers)

    text = ctx.tree.read_text('LICENSE')
    if text is None:
        ctx.report('TF504', 'LICENSE', 'Missing.')
    elif expression is not None:
        declared = licenses.header(text)
        if declared is None:
            # Suggest the header only for a valid expression (TF502 reports the others)
            valid = licenses.check(expression) if isinstance(expression, str) else None
            ctx.report(
                'TF505',
                'LICENSE',
                'No SPDX-License-Identifier header line.',
                suggestion=(
                    f'SPDX-License-Identifier: {valid.normalized}'
                    if valid is not None and valid.valid
                    else None
                ),
            )
        elif not licenses.same(declared, expression):
            ctx.report('TF505', 'LICENSE', f'Header says {declared!r}; License is {expression!r}.')

    used: set[str] = set()
    for path, value in sidecar_licenses(ctx).items():
        result = report_expression(ctx, path, value)
        if result:
            used |= set(result.identifiers)

    # Licenses of atlases (rows of the atlases table; reported by TF605)
    from .atlases import atlas_table

    table = atlas_table(ctx)
    if table is not None and 'license' in table.columns:
        for value in table.column('license'):
            result = licenses.check(value)
            if result.valid:
                used |= set(result.identifiers)

    texts = {
        p[len(LICENSES_DIR) : -len('.txt')]
        for p in ctx.files
        if p.startswith(LICENSES_DIR) and p.endswith('.txt')
    }
    for key in sorted(k for k in used - template_ids - texts if not is_global(k)):
        ctx.report('TF506', f'{LICENSES_DIR}{key}.txt', f'{key} is used but its text is missing.')
    for key in sorted(texts):
        path = f'{LICENSES_DIR}{key}.txt'
        if is_global(key):
            ctx.report('TF507', path, f'The Archive holds the text of {key}: tf::{path}.')
        elif key not in used:
            ctx.report('TF507', path, f'{key} is not used.')
