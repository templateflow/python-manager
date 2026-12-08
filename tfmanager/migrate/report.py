"""The documents of a migration plan.

* ``plan.json`` (:func:`document`, schema ``tfmanager.migration-plan/1``): everything
  ``tfmgr migrate apply`` needs, with the checkout: the inputs and their hashes, the base
  and the result (fingerprints, manifests, rows), the renames with the rules that fired,
  the files written (full text and git blob sha), the findings, the validation predicted,
  the files of ``scripts/`` with the text that refers to changed files, and the titles and bodies
  of the two commits (``apply`` numbers them when it makes both);
* ``plan.md`` (:func:`plan_md`): the complete plan, for review, with the diff of every
  file written;
* ``pr.md`` (:func:`pr_md`): the body of the template's pull request, which fits GitHub's
  limit (the pull request shows the diffs);
* ``summary.md`` (:func:`summary_md`): one row per template, for ``--all``.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from .config import Config
from .engine import Plan
from .names import V2_ONLY, rows_of
from .renames import dump_fragment
from .scripts import NAME, PATTERN, PIECE, Mention
from .snapshot import NA, Snapshot

SCHEMA = 'tfmanager.migration-plan/1'
#: GitHub's limit on the body of a pull request (characters)
PR_LIMIT = 65536
BRANCH = 'migrate/2.0.0'
#: Groups and texts longer than this fold in plan.md
FOLD = 20


def blob_sha(data: bytes) -> str:
    """The git (SHA-1) object id of a blob with ``data``.

    >>> blob_sha(b'a\\n')
    '78981922613b2afb6025042ff6bd878ac1994e85'
    """
    return hashlib.sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()


def _n(count: int, word: str, plural: str | None = None) -> str:
    """``1 file``, ``2 files``.

    >>> _n(1, 'file'), _n(2, 'file'), _n(2, 'copy', 'copies')
    ('1 file', '2 files', '2 copies')
    """
    return f'{count} {word if count == 1 else plural or word + "s"}'


def _order(path: str) -> bytes:
    return path.encode()


def _is_code(name: str, prefix: str) -> bool:
    return len(name) == 3 and name[0] == prefix and name[1:].isdigit()


def _counts(names) -> list[list]:
    """``[[name, count], ...]``: codes first, by code, then config decisions by name."""
    counts = Counter(names)
    return [
        [k, counts[k]]
        for k in sorted(counts, key=lambda k: (not (k[:1] in 'RT' and k[1:].isdigit()), k))
    ]


def _kind(path: str, old: str | None, frozen: set[str]) -> str:
    if old is None:
        return 'new'
    if old == path:
        return 'changed'
    return 'frozen' if old in frozen else 'renamed'


def _issues(issues, severities=('error', 'warning')) -> list[list[str]]:
    return sorted(
        [i.code, i.severity, i.path or '', i.message] for i in issues if i.severity in severities
    )


#: The commits of a plan, in order, and their titles
TITLES = {
    'names': 'migrate(2.0): file names of TemplateFlow 2.0',
    'content': 'migrate(2.0): metadata of TemplateFlow 2.0',
}


def _messages(plan: Plan, version: str, date: str) -> list[dict]:
    names = plan.names
    renamed = [o for o in names.renames if o not in names.merged]
    rules = _counts(r for o in renamed for r in names.rules.get(o, ()))
    parts = [f'{_n(len(renamed), "file")} renamed ({", ".join(f"{k} {n}" for k, n in rules)})']
    if names.merged:
        parts.append(f'{len(names.merged)} merged into a file with the same bytes')
    if names.removed:
        by = _counts(names.removed.values())
        parts.append(f'{len(names.removed)} removed ({", ".join(f"{k} {n}" for k, n in by)})')
    added = len(rows_of(names))
    first = (
        '; '.join(parts) + f'.\n.renames.tsv: {_n(len(plan.names_rows), "row")} ({added} new).\n'
    )
    content = plan.content
    done = _counts(c for codes in content.transforms.values() for c in codes)
    lines = [
        f'{_n(len(content.writes), "file")} written ({", ".join(f"{k} {n}" for k, n in done)})'
        + (f', {len(content.deleted)} deleted' if content.deleted else '')
        + '.'
    ]
    if content.hidden:
        lines.append(f'{", ".join(sorted(content.hidden))} normalized.')
    frozen = [o for o, n in plan.rows.items() if n == NA and o in names.renames]
    if frozen:
        lines.append(
            f'.renames.tsv: n/a rows for {_n(len(frozen), "renamed file")} whose bytes change '
            '(their old names keep their old bytes).'
        )
    if content.flip:
        lines.append(
            'BIDSVersion 1.11.0 and TemplateFlowVersion 2.0.0: the result is strict-clean.'
        )
    else:
        errors = sum(i.severity == 'error' for i in content.after)
        lines.append(f'Versions unchanged: {_n(errors, "strict error")} left.')
    second = '\n'.join(lines) + '\n'
    footer = f'\nPlanned by tfmanager {version} on {date}, from {plan.base}.\n'
    return [
        {'part': part, 'title': TITLES[part], 'body': body + footer}
        for part, body in (('names', first), ('content', second))
    ]


def document(
    plan: Plan,
    snapshot: Snapshot,
    config: Config,
    *,
    version: str,
    date: str,
    inputs: Mapping,
) -> dict:
    """``plan.json``: the plan, self-contained (``apply`` needs only it and the checkout)."""
    names, content = plan.names, plan.content
    old_of = {new: old for old, new in names.new_paths(snapshot.entries).items()}
    frozen = {o for o, n in plan.rows.items() if n == NA}
    writes = []
    for path in sorted(content.writes, key=_order):
        data = content.writes[path]
        old = old_of.get(path)
        writes.append(
            {
                'path': path,
                'kind': _kind(path, old, frozen),
                'old': old,
                'by': list(content.transforms.get(path, ())),
                'sha': blob_sha(data),
                'size': len(data),
                'text': data.decode('utf-8'),
            }
        )
    result = plan.entries(snapshot)
    edits = sorted({c for codes in content.transforms.values() for c in codes if c[:1] != 'T'})
    return {
        'schema': SCHEMA,
        'template': plan.template,
        'status': 'blocked' if plan.blocked else 'ready',
        'flip': content.flip,
        'tfmanager': version,
        'date': date,
        'branch': BRANCH,
        'inputs': dict(inputs),
        'policies': dict(config.policies),
        'base': {
            'fingerprint': plan.base,
            'rows': [list(r) for r in snapshot.rows],
            'manifest': [
                [p, e.size, e.md5, e.annexed]
                for p, e in sorted(snapshot.entries.items(), key=lambda i: _order(i[0]))
            ],
        },
        'names': {
            'renames': [
                {'old': o, 'new': n, 'rules': list(names.rules.get(o, ()))}
                for o, n in sorted(names.renames.items(), key=lambda i: _order(i[0]))
                if o not in names.merged
            ],
            'merged': [
                {'old': o, 'new': names.renames[o], 'rules': list(names.rules.get(o, ()))}
                for o in sorted(names.merged, key=_order)
            ],
            'removed': [
                {'old': o, 'by': names.removed[o]} for o in sorted(names.removed, key=_order)
            ],
            'rows': [list(r) for r in plan.names_rows],
            'fingerprint': plan.names_result,
        },
        'content': {
            'writes': writes,
            'deleted': sorted(content.deleted, key=_order),
            'hidden': [
                {'path': p, 'sha': blob_sha(d), 'text': d.decode('utf-8')}
                for p, d in sorted(content.hidden.items())
            ],
            'rows': [list(r) for r in plan.fragment],
            'fingerprint': plan.result,
            'manifest': [
                [p, e.size, e.md5] for p, e in sorted(result.items(), key=lambda i: _order(i[0]))
            ],
        },
        'rows': [[o, n] for o, n in sorted(plan.rows.items(), key=lambda i: _order(i[0]))],
        'decisions': {
            'names': _counts(
                r for rules in names.rules.values() for r in rules if not _is_code(r, 'R')
            ),
            'edits': edits,
            'licenses': [e.id for e in config.licenses_for(plan.template)],
            'atlases': [a.atlas for a in config.atlases_for(plan.template)],
        },
        'findings': [
            {
                'code': f.code,
                'path': f.path,
                'message': f.message,
                'proposal': f.proposal,
                'blocking': f.blocking,
            }
            for f in plan.findings
        ],
        'validation': {
            'before': _issues(plan.before),
            'after': _issues(content.after),
        },
        'scripts': [
            {
                'path': path,
                'read': mentions is not None,
                'names': [_mention(m) for m in mentions or ()],
            }
            for path, mentions in plan.scripts.items()
        ],
        'commits': _messages(plan, version, date),
    }


# Markdown --------------------------------------------------------------------------------


def _cell(text) -> str:
    return str(text).replace('|', '\\|').replace('\n', ' ')


def _table(header: list[str], rows: list[list]) -> str:
    lines = ['| ' + ' | '.join(header) + ' |', '|' + '---|' * len(header)]
    lines += ['| ' + ' | '.join(_cell(c) for c in row) + ' |' for row in rows]
    return '\n'.join(lines) + '\n'


def _fold(summary: str, body: str, n: int) -> str:
    if n <= FOLD:
        return body
    return f'<details><summary>{summary}</summary>\n\n{body}\n</details>\n'


def _errors(issues: list[list[str]]) -> Counter:
    return Counter(code for code, severity, *_ in issues if severity == 'error')


def _status(doc: dict) -> str:
    blocking = [f for f in doc['findings'] if f['blocking']]
    if blocking:
        status = f'**Blocked**: {len(blocking)} findings need a decision.'
    else:
        status = '**Ready** to apply.'
    if doc['flip']:
        versions = 'The result is strict-clean: BIDSVersion 1.11.0, TemplateFlowVersion 2.0.0.'
    else:
        n = sum(_errors(doc['validation']['after']).values())
        versions = f'The result is not strict-clean ({n} errors): its versions stay as they are.'
    return f'{status} {versions}'


def _overview(doc: dict) -> str:
    names, content = doc['names'], doc['content']
    before, after = _errors(doc['validation']['before']), _errors(doc['validation']['after'])
    added = Counter('n/a' if n == NA else 'rename' for _, n in doc['rows'])
    rows = [
        ['Base', f'`{doc["base"]["fingerprint"]}` ({_source(doc["inputs"])})'],
        ['Result', f'`{content["fingerprint"]}`'],
        [
            'Names',
            f'{len(names["renames"])} renamed, {len(names["merged"])} merged, '
            f'{len(names["removed"])} removed',
        ],
        [
            'Content',
            f'{_n(len(content["writes"]), "file")} written, {len(content["deleted"])} deleted',
        ],
        [
            '.renames.tsv',
            f'{_n(len(doc["base"]["rows"]), "row")} before, {len(content["rows"])} after '
            f'({added["rename"]} renames, {added["n/a"]} n/a added)',
        ],
        ['Strict errors', f'{sum(before.values())} before, {sum(after.values())} after'],
        ['Planned', f'{doc["date"]}, tfmanager {doc["tfmanager"]}'],
    ]
    return _table(['', ''], rows)


def _source(inputs: Mapping) -> str:
    source = inputs.get('source', {})
    if source.get('kind') == 'checkout':
        return f'checkout at {source.get("commit", "?")[:12]}'
    if source.get('kind') == 'v2-zip':
        return f'v2 skeleton, md5 {source.get("md5", "?")[:12]}'
    return source.get('kind', 'unknown source')


def _findings(doc: dict, proposals: bool = True) -> str:
    blocking = [f for f in doc['findings'] if f['blocking']]
    notes = [f for f in doc['findings'] if not f['blocking']]
    out = ''
    if blocking:
        out += '## Needs a decision\n\n'
        for f in blocking:
            out += f'### {f["code"]} `{f["path"]}`\n\n{f["message"]}\n\n'
            if proposals and f['proposal']:
                out += f'```yaml\n{f["proposal"].rstrip()}\n```\n\n'
    if notes:
        out += '## Notes\n\n' + _table(
            ['Code', 'Path', 'Note'],
            [[f['code'], f'`{f["path"]}`', f['message']] for f in notes],
        )
        out += '\n'
    return out


def _rule_groups(doc: dict) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for item in doc['names']['renames']:
        groups.setdefault(' '.join(item['rules']) or '(none)', []).append(item)
    return dict(sorted(groups.items()))


def _decisions(doc: dict) -> str:
    d = doc['decisions']
    lines = []
    if d['names']:
        lines.append('- Names: ' + ', '.join(f'`{k}` ({_n(n, "file")})' for k, n in d['names']))
    if d['edits']:
        lines.append('- Edits: ' + ', '.join(f'`{k}`' for k in d['edits']))
    if d['licenses']:
        lines.append('- Licenses: ' + ', '.join(f'`{k}`' for k in d['licenses']))
    if d['atlases']:
        lines.append('- Atlases table rows: ' + ', '.join(d['atlases']))
    if not lines:
        return ''
    return '## Decisions of the config used\n\n' + '\n'.join(lines) + '\n\n'


def _diff(old: str, new: str, path: str) -> str:
    lines = difflib.unified_diff(
        old.splitlines(), new.splitlines(), f'a/{path}', f'b/{path}', lineterm='', n=2
    )
    return '\n'.join(lines)


def _impact(doc: dict) -> str:
    names, content = doc['names'], doc['content']
    manifest = {p: (size, md5) for p, size, md5, _ in doc['base']['manifest']}
    annexed = {p for p, _, _, annex in doc['base']['manifest'] if annex}
    moved = [r for r in names['renames'] if r['old'] in annexed]
    size = sum(manifest[r['old']][0] or 0 for r in moved)
    kinds = Counter(w['kind'] for w in content['writes'])
    new = [w['path'] for w in content['writes'] if w['kind'] == 'new']
    v2 = sum(any(r.match(p) for r in V2_ONLY) for p in new)
    changed = [w['path'] for w in content['writes'] if w['kind'] == 'changed']
    listed = ', '.join(f'`{p}`' for p in changed[:12]) + (', ...' if len(changed) > 12 else '')
    lines = [
        f'- Old names kept: {_n(sum(1 for _, n in doc["rows"] if n != NA), "rename row")}. Their '
        'S3 keys keep serving the files, and released clients keep listing them.',
        f'- Frozen: {_n(kinds["frozen"], "renamed text file")} whose bytes change. Their old '
        'names keep their old bytes (n/a rows); 26.0 serves them with a warning.',
        f'- New S3 keys: {_n(len(moved), "annexed file")}, also stored under the new names '
        f'({size / 1e6:.1f} MB); the old keys stay.',
        f'- Changed in place: {_n(len(changed), "file")}, changed for every client'
        + (f' ({listed}).' if changed else '.'),
        f'- New files: {len(new)}, of which {v2} only TemplateFlow 2.0 clients list '
        '(docs/, the atlases and cohorts tables, the atlas descriptions).',
    ]
    return '## Impact\n\n' + '\n'.join(lines) + '\n\n'


def _validation(doc: dict) -> str:
    before, after = _errors(doc['validation']['before']), _errors(doc['validation']['after'])
    codes = sorted(set(before) | set(after))
    out = '## Validation (strict, metadata)\n\n'
    out += _table(['Code', 'Before', 'After'], [[c, before[c], after[c]] for c in codes])
    remaining = [i for i in doc['validation']['after'] if i[1] == 'error']
    if remaining:
        body = _table(['Code', 'Path', 'Message'], [[c, f'`{p}`', m] for c, _, p, m in remaining])
        out += '\n' + _fold(f'{len(remaining)} errors remain', body, len(remaining))
    return out + '\n'


def _mention(m: Mention) -> dict:
    """A mention of plan.json: ``kind`` and ``names`` only for patterns and pieces."""
    out = {'line': m.line, 'old': m.old, 'new': m.new}
    if m.kind != NAME:
        out |= {'kind': m.kind, 'names': [list(pair) for pair in m.names]}
    return out


def _scripts(doc: dict, shown: int | None = None) -> str:
    """The files of ``scripts/``: kept as they are, with the changed names they contain.

    ``shown`` keeps that many rows (pr.md, when its body is too long): first the files that
    contain old names, then the others, each in path order.
    """
    scripts = doc.get('scripts') or []
    if not scripts:
        return ''

    def renamed(new: str) -> str:
        return 'removed (n/a row)' if new == NA else f'`{new}`'

    def name(m: dict) -> str:
        kind, line = m.get('kind', NAME), f'l.{m["line"]}'
        if kind == PATTERN:
            (old, new), count = m['names'][0], len(m['names'])
            first = f'`{old}` → {renamed(new)}'
            if count == 1:
                return f'{line} builds 1 old name: {first}'
            return f'{line} builds {count} old names, e.g. {first}'
        if kind == PIECE:
            news = [n for n in m['new'].split(' or ') if n != NA]
            if not news:
                old, new = m['names'][0]
                return f'{line} `{m["old"]}` (in no new name; e.g. `{old}` → `{new}`)'
            dropped = ', or dropped' if NA in m['new'].split(' or ') else ''
            return (
                f'{line} `{m["old"]}` (renamed to {" or ".join(f"`{n}`" for n in news)}{dropped})'
            )
        return f'{line} `{m["old"]}` → {renamed(m["new"])}'

    kept = sorted(sorted(range(len(scripts)), key=lambda i: not scripts[i]['names'])[:shown])
    rows = [
        [
            f'`{s["path"]}`',
            '<br>'.join(name(m) for m in s['names'])
            if s['names']
            else ('none found' if s['read'] else 'not read (annexed)'),
        ]
        for s in (scripts[i] for i in kept)
    ]
    more = len(scripts) - len(rows)
    return (
        '## Scripts (kept as they are)\n\n'
        + _table(['File', 'Old names it contains or builds'], rows)
        + (f'\n... and {_n(more, "more file")} (plan.md lists them all).\n' if more else '')
        + '\nThe migration leaves `scripts/` as it is: the scripts write the names of '
        'TemplateFlow 1.x. Besides names in full, the table lists names with placeholders '
        '(`{...}`, `%s`, `$var`, `*`) that match old names and not their new names, and '
        'pieces of old names that no new name has. Names put together in other ways are not '
        'checked.\n\n'
    )


def _apply(doc: dict) -> str:
    return (
        '## Apply\n\n```shell\n'
        f'tfmgr migrate apply {doc["template"]}/plan.json path/to/{doc["template"]}\n'
        '```\n\nIt builds the commits (file names, then metadata; one that would change '
        f'nothing is left out) on a new branch (`{doc["branch"]}`), and never pushes.\n'
    )


def plan_md(doc: dict, snapshot: Snapshot) -> str:
    """The complete plan, for review: every rename and the diff of every file written."""
    out = f'# Migration of {doc["template"]} to TemplateFlow 2.0\n\n{_status(doc)}\n\n'
    out += _overview(doc) + '\n' + _findings(doc) + _decisions(doc)
    names = doc['names']
    out += '## Renames\n\n'
    for rules, items in _rule_groups(doc).items():
        body = _table(
            ['Old name', 'New name'], [[f'`{i["old"]}`', f'`{i["new"]}`'] for i in items]
        )
        out += (
            f'### {rules}: {_n(len(items), "file")}\n\n'
            + _fold(_n(len(items), 'file'), body, len(items))
            + '\n'
        )
    if names['merged']:
        out += (
            '### Merged into a file with the same bytes\n\n'
            + _table(
                ['Old name', 'Now'], [[f'`{i["old"]}`', f'`{i["new"]}`'] for i in names['merged']]
            )
            + '\n'
        )
    if names['removed']:
        out += (
            '### Removed (n/a rows)\n\n'
            + _table(
                ['Old name', 'Decision'],
                [[f'`{i["old"]}`', f'`{i["by"]}`'] for i in names['removed']],
            )
            + '\n'
        )
    out += '## Content\n\n'
    for w in doc['content']['writes']:
        kind = {
            'new': 'new file',
            'changed': 'changed in place',
            'renamed': f'renamed from `{w["old"]}`',
            'frozen': f'renamed from `{w["old"]}`; its old name keeps its old bytes (n/a row)',
        }[w['kind']]
        out += f'### `{w["path"]}`\n\n{kind}; by {", ".join(w["by"]) or "?"}.\n\n'
        if w['kind'] == 'new':
            text = w['text']
        else:
            entry = snapshot.entries.get(w['old'])
            old = entry.content.decode('utf-8', 'replace') if entry and entry.content else ''
            text = _diff(old, w['text'], w['path'])
        lang = 'diff' if w['kind'] != 'new' else ''
        n = text.count('\n')
        out += _fold(f'{n} lines', f'```{lang}\n{text.rstrip()}\n```\n', n // 4) + '\n'
    if doc['content']['deleted']:
        out += '### Deleted\n\n' + ''.join(f'- `{p}`\n' for p in doc['content']['deleted']) + '\n'
    for h in doc['content']['hidden']:
        out += f'### `{h["path"]}`\n\n```\n{h["text"].rstrip()}\n```\n\n'
    out += _scripts(doc)
    old_rows = dump_fragment(tuple(r) for r in doc['base']['rows'])
    new_rows = dump_fragment(tuple(r) for r in doc['content']['rows'])
    diff = _diff(old_rows, new_rows, '.renames.tsv')
    n = diff.count('\n')
    out += '## .renames.tsv\n\n' + _fold(f'{n} lines', f'```diff\n{diff}\n```\n', n // 4) + '\n'
    out += _validation(doc) + _impact(doc) + _apply(doc)
    return out


def pr_md(doc: dict, limit: int = PR_LIMIT) -> str:
    """The body of the template's pull request: the plan without diffs, within ``limit``."""
    head = (
        f'## Migration to TemplateFlow 2.0\n\n{_status(doc)} Planned by `tfmgr migrate plan`; '
        'the Files tab shows every change.\n\n' + _overview(doc) + '\n'
    )
    head += _findings(doc, proposals=False) + _decisions(doc)
    groups = _rule_groups(doc)
    names = (
        '## Names\n\n'
        + _table(
            ['Rules', 'Files', 'Example'],
            [[k, len(v), f'`{v[0]["old"]}` → `{v[0]["new"]}`'] for k, v in groups.items()],
        )
        + (
            f'\nMerged: {", ".join(f"`{i['old']}`" for i in doc["names"]["merged"])}.\n'
            if doc['names']['merged']
            else ''
        )
        + (
            f'\nRemoved: {", ".join(f"`{i['old']}`" for i in doc["names"]["removed"])}.\n'
            if doc['names']['removed']
            else ''
        )
        + '\n'
    )
    tail = _validation(doc) + _impact(doc)
    writes = doc['content']['writes']
    kinds = {
        'new': 'new',
        'changed': 'in place',
        'renamed': 'renamed',
        'frozen': 'renamed, n/a row',
    }
    rows = [[f'`{w["path"]}`', kinds[w['kind']], ', '.join(w['by'])] for w in writes]
    # Too long: the content table loses rows, then the scripts table (plan.md has them all)
    scripts = len(doc.get('scripts') or [])
    sizes = [(shown, None) for shown in range(len(rows), -1, -1)]
    sizes += [(0, kept) for kept in range(scripts - 1, -1, -1)]
    for shown, kept in sizes:
        more = len(rows) - shown
        content = '## Content\n\n' + _table(['File', 'Change', 'By'], rows[:shown])
        if more:
            content += f'\n... and {_n(more, "more file")} (plan.md lists them all).\n'
        text = head + names + content + '\n' + _scripts(doc, kept) + tail
        if len(text) <= limit:
            return text
    raise ValueError(f'{doc["template"]}: the pull request body exceeds {limit} characters.')


def summary_md(docs: Mapping[str, dict]) -> str:
    """One row per template (``tfmgr migrate plan --all``)."""
    ready = sum(d['status'] == 'ready' for d in docs.values())
    flips = sum(d['flip'] for d in docs.values())
    out = (
        f'# Migration plans: {len(docs)} templates\n\n'
        f'{ready} ready, {len(docs) - ready} blocked; '
        f'{flips} strict-clean (their versions flip).\n\n'
    )
    rows = []
    for name in sorted(docs, key=str.lower):
        d = docs[name]
        before = sum(_errors(d['validation']['before']).values())
        after = sum(_errors(d['validation']['after']).values())
        blocking = sorted({f['code'] for f in d['findings'] if f['blocking']})
        rows.append(
            [
                f'[{name}]({name}/plan.md)',
                d['status'],
                len(d['names']['renames']),
                len(d['content']['writes']),
                len(d['rows']),
                f'{before} → {after}',
                'yes' if d['flip'] else 'no',
                ', '.join(blocking),
            ]
        )
    return out + _table(
        [
            'Template',
            'Status',
            'Renamed',
            'Written',
            'Rows added',
            'Strict errors',
            'Flip',
            'Blocking',
        ],
        rows,
    )


def write_plan(out: str | os.PathLike, doc: dict, snapshot: Snapshot) -> str:
    """Write plan.json, plan.md, pr.md and renames.tsv into ``out``.

    Returns the sha256 of plan.json (``apply`` writes it into the commits). All four are
    built before any is written, so an error (a pull request body too long) leaves no
    partial plan.
    """
    out = Path(out)
    data = (json.dumps(doc, indent=2, ensure_ascii=False) + '\n').encode()
    texts = {
        'plan.md': plan_md(doc, snapshot),
        'pr.md': pr_md(doc),
        'renames.tsv': dump_fragment(tuple(r) for r in doc['content']['rows']),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / 'plan.json').write_bytes(data)
    for name, text in texts.items():
        (out / name).write_text(text)
    return hashlib.sha256(data).hexdigest()
