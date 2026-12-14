"""Output formats of ``tfmgr validate``."""

from __future__ import annotations

import json
from collections import Counter

from .core import Issue, sort_issues

FORMATS = ('human', 'json', 'github', 'markdown')
#: The page of the website that describes every rule (one anchor per code, ``#tf504``)
DOCS = 'https://www.templateflow.org/contributing/validation/'


def summary(issues: list[Issue]) -> dict[str, int]:
    counts = Counter(i.severity for i in issues)
    return {s: counts.get(s, 0) for s in ('error', 'warning', 'info')}


def render(
    issues: list[Issue], fmt: str = 'human', meta: dict | None = None, show_info: bool = False
) -> str:
    meta = meta or {}
    shown = [i for i in sort_issues(issues) if show_info or i.severity != 'info' or fmt == 'json']
    if fmt == 'json':
        return json.dumps(
            {**meta, 'summary': summary(issues), 'issues': [i.as_dict() for i in shown]},
            indent=2,
            ensure_ascii=False,
        )
    if fmt == 'github':
        level = {'error': 'error', 'warning': 'warning', 'info': 'notice'}
        lines = []
        for i in shown:
            message = f'{i.code} {i.slug}: {i.message}'
            if i.suggestion:
                message += f' Suggested: {i.suggestion}'
            lines.append(
                f'::{level[i.severity]} file={i.location},title={i.code}::{_escape(message)}'
            )
        return '\n'.join(lines)
    if fmt == 'markdown':
        return _markdown(issues, shown, meta)
    return _human(issues, shown, meta)


def _escape(text: str) -> str:
    return text.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')


def _human(issues, shown, meta) -> str:
    lines = []
    current = None
    for i in shown:
        if i.template != current:
            current = i.template
            lines.append(f'\n{current or "Archive"}')
        line = f'  {i.severity.upper():7} {i.code} {i.slug:24} {i.path or ""}: {i.message}'
        if i.autofix:
            line += ' [fix]' if i.autofix == 'safe' else ' [fix-unsafe]'
        if i.suggestion:
            line += f'\n{"":44}-> {i.suggestion}'
        lines.append(line)
    counts = summary(issues)
    tail = ', '.join(f'{n} {s}{"s" if n != 1 else ""}' for s, n in counts.items())
    mode = f' ({meta["mode"]} mode)' if meta.get('mode') else ''
    lines.append(f'\n{tail}{mode}.')
    return '\n'.join(lines).lstrip('\n')


def _markdown(issues, shown, meta) -> str:
    counts = summary(issues)
    status = 'passed' if counts['error'] == 0 else 'failed'
    lines = [
        f'**Validation {status}**: {counts["error"]} errors, {counts["warning"]} warnings'
        f' (rule set {meta.get("ruleset", "?")}, {meta.get("mode", "?")} mode).',
    ]
    if not shown:
        return lines[0]
    by_code = Counter((i.severity, i.code, i.slug) for i in shown)
    lines += ['', '| Severity | Rule | Files |', '|---|---|---|']
    for (severity, code, slug), n in sorted(by_code.items()):
        lines.append(f'| {severity} | [{code}]({DOCS}#{code.lower()}) {slug} | {n} |')
    lines += ['', '<details><summary>All issues</summary>', '']
    for i in shown[:500]:
        hint = f' (suggested: `{i.suggestion}`)' if i.suggestion else ''
        lines.append(f'- **{i.code}** `{i.path or i.template}`: {i.message}{hint}')
    if len(shown) > 500:
        lines.append(f'- ... and {len(shown) - 500} more.')
    lines += ['', '</details>']
    return '\n'.join(lines)
