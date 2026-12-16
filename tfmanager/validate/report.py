"""Output formats of ``tfmgr validate``.

:func:`markdown` is also the report other programs publish (e.g. as the summary of a
GitHub Actions run): it takes the JSON form of a validation, and keeps its size under
GitHub's limit for step summaries.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping

from .core import SEVERITIES, Issue, sort_issues

FORMATS = ('human', 'json', 'github', 'markdown')
#: The page of the website that describes every rule (one anchor per code, ``#tf504``)
DOCS = 'https://www.templateflow.org/contributing/validation/'
#: Default size limit of :func:`markdown` (GitHub keeps at most 1 MiB per step summary)
MAX_BYTES = 900 * 1024
#: Longest text taken from a template (a path, a message) into the Markdown report
MAX_FIELD = 500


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
        return markdown({**meta, 'issues': issues}, show_info=show_info)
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


# Markdown ----------------------------------------------------------------------------------

_CODE_SPAN = re.compile(r'(`+)(.+?)\1')
_RULE_CODE = re.compile(r'^TF[0-9]{3}$')


def _rule_text(text: str) -> str:
    """Prose of the rule set (trusted): ``<`` and ``>`` outside code spans are escaped."""
    out, last = [], 0
    for match in _CODE_SPAN.finditer(text):
        out.append(text[last : match.start()].replace('<', '&lt;').replace('>', '&gt;'))
        out.append(match.group(0))
        last = match.end()
    out.append(text[last:].replace('<', '&lt;').replace('>', '&gt;'))
    return ''.join(out)


def _code(text, cell: bool = False) -> str:
    """Text that does not come from the rule set (a path, a message) as one code span.

    It stays on one line, at most ``MAX_FIELD`` characters, and cannot close the span, so
    it adds no markup, link or mention. In a table ``cell``, ``|`` is escaped.
    """
    text = ' '.join(str(text).split())
    if len(text) > MAX_FIELD:
        text = text[: MAX_FIELD - 3] + '...'
    text = text.replace('`', "'")
    if cell:
        text = text.replace('|', '\\|')
    return f'`{text}`' if text else "`''`"


def _plural(n: int, word: str) -> str:
    return f'{n} {word}{"" if n == 1 else "s"}'


def _as_dict(issue: Issue | Mapping) -> dict:
    return issue.as_dict() if isinstance(issue, Issue) else dict(issue)


def _issue_line(issue: dict, locate) -> str:
    line = f'- {_code(locate(issue))}: {_code(issue.get("message", ""))}'
    if issue.get('suggestion'):
        line += f' Suggested: {_code(issue["suggestion"])}'
    return line


def _sections(
    head: list[str],
    rules: list[tuple[list[str], list[str]]],
    skipped: list[str],
    cap: int | None,
) -> str:
    """The report, each list cut at ``cap`` items (``None``: no cut)."""

    def listing(lines: list[str]) -> list[str]:
        if cap is None or len(lines) <= cap:
            return lines
        return [*lines[:cap], f'- ... and {len(lines) - cap} more.']

    out = list(head)
    for header, lines in rules:
        out += ['', *header, '', *listing(lines)]
    if skipped:
        out += ['', '### Not checked', '', *listing(skipped)]
    return '\n'.join(out)


def markdown(
    result: Mapping | Iterable[Issue],
    *,
    not_checked: Iterable[tuple[str, str]] | Mapping[str, str] | None = None,
    max_bytes: int = MAX_BYTES,
    show_info: bool = False,
) -> str:
    """The Markdown report of a validation, e.g. for the summary of a GitHub Actions run.

    Parameters
    ----------
    result
        A validation, as ``tfmgr validate --format json`` writes it (``ruleset``,
        ``mode``, ``level`` and ``issues``, a list of :class:`~.core.Issue` or of their
        dictionaries), or just its issues.
    not_checked
        Files the caller did not check, with the reason: ``(path, reason)`` pairs or a
        ``{path: reason}`` mapping.
    max_bytes
        Largest size of the report (UTF-8): when it is over, each list of issues is cut
        (``... and N more``), the same number of items for every rule.
    show_info
        Also list informational issues (always counted).

    The report opens with the outcome and the counts, then a table of the rules with
    issues, each linked to its description on the website. A section per rule follows,
    with its summary, how to fix it, and its issues (path, message and suggestion), then
    the files not checked. Text that does not come from the rule set (paths, messages,
    suggestions, reasons) is shown as code, so that it cannot add markup or links, or
    mention anyone.

    >>> issue = Issue('TF504', 'missing-license-file', 'error', 'Missing.', 'tpl-X', 'LICENSE')
    >>> report = markdown({'ruleset': '2.0.0', 'mode': 'strict', 'issues': [issue]},
    ...                   not_checked={'tpl-X_T1w.nii.gz': 'over 2 GB'})
    >>> print(report.splitlines()[0])
    **Validation failed**: 1 errors, 0 warnings (rule set 2.0.0, strict mode). 1 file not checked.
    >>> '- `LICENSE`: `Missing.`' in report
    True
    >>> '- `tpl-X_T1w.nii.gz`: `over 2 GB`' in report
    True
    """
    from ..ruleset import load_ruleset

    meta = dict(result) if isinstance(result, Mapping) else {'issues': list(result)}
    issues = [_as_dict(i) for i in meta.get('issues') or ()]
    counts = Counter(i.get('severity') for i in issues)
    if isinstance(not_checked, Mapping):
        not_checked = not_checked.items()
    skipped_items = sorted(not_checked or ())

    status = 'passed' if counts['error'] == 0 else 'failed'
    head = [
        f'**Validation {status}**: {counts["error"]} errors, {counts["warning"]} warnings'
        f' (rule set {meta.get("ruleset", "?")}, {meta.get("mode", "?")} mode).',
    ]
    if skipped_items:
        head[0] += f' {_plural(len(skipped_items), "file")} not checked.'
    shown = [i for i in issues if show_info or i.get('severity') != 'info']
    skipped = [f'- {_code(path)}: {_code(reason)}' for path, reason in skipped_items]
    if not shown and not skipped:
        return head[0]

    templates = {i.get('template') for i in shown}

    def locate(issue: dict) -> str:
        if len(templates) > 1:
            return '/'.join(p for p in (issue.get('template'), issue.get('path')) if p)
        return issue.get('path') or issue.get('template') or '(template)'

    order = {s: n for n, s in enumerate(SEVERITIES)}
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for issue in shown:
        group = (str(issue.get('severity')), str(issue.get('code')), str(issue.get('slug')))
        groups.setdefault(group, []).append(issue)
    keys = sorted(groups, key=lambda g: (order.get(g[0], 9), g[1]))

    known = load_ruleset().rules
    table = ['', '| Rule | Severity | Issues |', '|---|---|---|']
    rules = []
    for severity, code, slug in keys:
        found = sorted(
            groups[(severity, code, slug)], key=lambda i: (locate(i), str(i.get('message')))
        )
        rule = known.get(code) if _RULE_CODE.match(code) else None
        level = severity if severity in SEVERITIES else _code(severity, cell=True)
        if rule is not None:
            name = f'[{code}]({DOCS}#{code.lower()}) `{rule.slug}`'
            header = [f'#### {name}: {level}, {_plural(len(found), "issue")}', '']
            header.append(_rule_text(rule.summary))
            if rule.fix:
                header += ['', f'*How to fix it:* {_rule_text(rule.fix)}']
        else:
            name = f'{_code(code, cell=True)} {_code(slug, cell=True)}'
            header = [f'#### {name}: {level}, {_plural(len(found), "issue")}']
        table.append(f'| {name} | {level} | {len(found)} |')
        rules.append((header, [_issue_line(i, locate) for i in found]))
    if shown:
        head += table

    text = _sections(head, rules, skipped, None)
    if len(text.encode()) <= max_bytes:
        return text
    # Cut every list at the same length, the longest that fits
    low, high = 0, max(len(lines) for _, lines in [*rules, ([], skipped)])
    while low < high:
        cap = (low + high + 1) // 2
        if len(_sections(head, rules, skipped, cap).encode()) <= max_bytes:
            low = cap
        else:
            high = cap - 1
    text = _sections(head, rules, skipped, low)
    if len(text.encode()) <= max_bytes:
        return text
    # Not even the headers fit: keep whole lines from the top
    note = '\n\n*The report was cut to fit.*'
    budget = max(max_bytes - len(note.encode()), 0)
    kept = text.encode()[:budget].decode('utf-8', errors='ignore').rsplit('\n', 1)[0]
    return kept + note
