"""SPDX license expressions in TemplateFlow metadata.

``License`` fields hold SPDX license expressions (https://spdx.github.io/spdx-spec/v3.0.1/annexes/spdx-license-expressions/).
Terms that have no SPDX identifier use ``LicenseRef-<Name>``, with their text in the
template (``LICENSE``, or ``docs/licenses/LicenseRef-<Name>.txt``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache

LICENSE_REF = re.compile(r'^LicenseRef-[A-Za-z0-9.-]+$')
SPDX_ID = re.compile(r'^[A-Za-z0-9.+-]+$')
#: Header line of LICENSE files
HEADER = re.compile(r'^SPDX-License-Identifier:\s*(?P<expr>.+?)\s*$')
#: Software licenses, which don't fit data (TF508): the GPL family, MIT, BSD, Apache and the like
SOFTWARE_ONLY = re.compile(
    r'^(?:(?:A|L)?GPL-|MIT$|MIT-|BSD-|0BSD$|Apache-|MPL-|ISC$|Zlib$|EPL-|Artistic-|BSL-1\.0$|EUPL-)'
)


@dataclass(frozen=True)
class LicenseCheck:
    """The result of checking a license expression."""

    expression: str
    normalized: str | None = None
    """The expression with canonical identifiers (``None`` if it cannot be parsed)."""
    identifiers: tuple[str, ...] = ()
    """Canonical identifiers of the expression (SPDX ids and ``LicenseRef-``)."""
    invalid: tuple[str, ...] = ()
    """Symbols that are neither SPDX identifiers nor ``LicenseRef-``."""
    deprecated: dict[str, str] = field(default_factory=dict)
    """Deprecated identifiers and their replacement."""
    error: str | None = None

    @property
    def valid(self) -> bool:
        return self.error is None and not self.invalid

    @property
    def software_only(self) -> tuple[str, ...]:
        return tuple(i for i in self.identifiers if SOFTWARE_ONLY.match(i))


@cache
def _index() -> tuple[dict[str, str], dict[str, str]]:
    """Canonical SPDX ids (by lowercase id) and deprecated aliases (alias -> canonical)."""
    from license_expression import get_license_index

    canonical: dict[str, str] = {}
    aliases: dict[str, str] = {}
    for entry in get_license_index():
        key = entry.get('spdx_license_key')
        if not key or key.startswith('LicenseRef-'):
            continue
        canonical[key.lower()] = key
        for other in entry.get('other_spdx_license_keys') or ():
            if SPDX_ID.match(other) and not other.startswith('LicenseRef-'):
                aliases[other] = key
    return canonical, aliases


@cache
def _licensing():
    from license_expression import Licensing

    return Licensing()


def check(expression: str) -> LicenseCheck:
    """Check an SPDX license expression.

    >>> check('CC-BY-4.0').valid
    True
    >>> check('GPL-2.0').deprecated
    {'GPL-2.0': 'GPL-2.0-only'}
    >>> check('CC0-1.0 AND LicenseRef-MNI').normalized
    'CC0-1.0 AND LicenseRef-MNI'
    >>> check('CC-BY-4').invalid
    ('CC-BY-4',)
    >>> check('See LICENSE file').valid
    False
    """
    from license_expression import ExpressionError

    expression = (expression or '').strip()
    if not expression:
        return LicenseCheck(expression, error='The license is empty.')
    try:
        parsed = _licensing().parse(expression, validate=False, strict=True)
    except ExpressionError as exc:
        return LicenseCheck(expression, error=str(exc))
    if parsed is None:
        return LicenseCheck(expression, error='The license is empty.')

    canonical, aliases = _index()
    mapping: dict[str, str] = {}
    invalid: list[str] = []
    deprecated: dict[str, str] = {}
    for symbol in _licensing().license_symbols(parsed, unique=True, decompose=True):
        key = symbol.key
        if LICENSE_REF.match(key):
            mapping[key] = key
        elif key in aliases:
            deprecated[key] = aliases[key]
            mapping[key] = aliases[key]
        elif canonical.get(key.lower()) == key:
            mapping[key] = key
        else:
            invalid.append(key)

    normalized = None
    if not invalid:
        normalized = str(parsed)
        for old, new in mapping.items():
            if old != new:
                normalized = re.sub(
                    rf'(?<![A-Za-z0-9.+-]){re.escape(old)}(?![A-Za-z0-9.+-])', new, normalized
                )
    return LicenseCheck(
        expression=expression,
        normalized=normalized,
        identifiers=tuple(dict.fromkeys(mapping.values())),
        invalid=tuple(invalid),
        deprecated=deprecated,
    )


def suggest(key: str) -> str | None:
    """The canonical SPDX identifier for a misspelled one, if it is unambiguous.

    >>> suggest('cc-by-4.0')
    'CC-BY-4.0'
    >>> suggest('CC-BY-4')
    'CC-BY-4.0'
    >>> suggest('CC0')
    'CC0-1.0'
    """
    canonical, aliases = _index()
    if key in aliases:
        return aliases[key]
    if key.lower() in canonical:
        return canonical[key.lower()]
    candidates = [
        v
        for k, v in canonical.items()
        if k.startswith(f'{key.lower()}.') or k.startswith(f'{key.lower()}-')
    ]
    if len(candidates) == 1:
        return candidates[0]
    candidates = [
        c
        for c in candidates
        if c.lower() == f'{key.lower()}.0' or c.lower() == f'{key.lower()}-1.0'
    ]
    return candidates[0] if len(candidates) == 1 else None


def header(text: str | None) -> str | None:
    """The expression on the first line of a LICENSE file, if it has an SPDX header."""
    if not text:
        return None
    first = text.lstrip('﻿').splitlines()[0] if text.strip() else ''
    match = HEADER.match(first)
    return match.group('expr') if match else None


def same(a: str | None, b: str | None) -> bool:
    """Whether two expressions are equivalent (after normalization)."""
    if not a or not b:
        return False
    from license_expression import ExpressionError

    try:
        return _licensing().is_equivalent(a, b)
    except ExpressionError:
        return a.strip() == b.strip()
