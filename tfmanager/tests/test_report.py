"""The Markdown report: rule texts, issues by rule, files not checked, and its size."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from click.testing import CliRunner

from tfmanager.cli import cli
from tfmanager.ruleset import load_ruleset
from tfmanager.tests.conftest import LABEL, template_files
from tfmanager.validate import Issue, markdown, render
from tfmanager.validate.report import DOCS, MAX_BYTES

T = f'tpl-{LABEL}'


def issue(code, path, message='Problem.', suggestion=None, template=T, severity=None):
    rule = load_ruleset().rule(code)
    return Issue(code, rule.slug, severity or rule.severity, message, template, path, suggestion)


ISSUES = [
    issue('TF504', 'LICENSE', 'Missing.'),
    issue('TF103', f'{T}_res-1_atlas-X_dseg.nii.gz', 'Out of order.', f'{T}_atlas-X_res-1_dseg'),
    issue('TF103', f'{T}_res-2_atlas-X_dseg.nii.gz', 'Out of order.'),
    issue('TF700', None, 'Install tfmanager[content].'),
]
META = {'ruleset': '2.0.0', 'mode': 'strict', 'level': 'metadata'}


def test_rules_have_their_texts_and_issues():
    report = markdown({**META, 'issues': ISSUES})
    rules = load_ruleset().rules
    assert report.startswith('**Validation failed**: 3 errors, 0 warnings (rule set 2.0.0')
    # The table of rules, errors first, each linked to the website
    assert f'| [TF103]({DOCS}#tf103) `entity-order` | error | 2 |' in report
    assert f'| [TF504]({DOCS}#tf504) `missing-license-file` | error | 1 |' in report
    assert report.index('#### [TF103]') < report.index('#### [TF504]')
    # Each rule with issues: its summary and how to fix it
    for code in ('TF103', 'TF504'):
        assert rules[code].summary in report
        assert f'*How to fix it:* {rules[code].fix}' in report
    # Issues by rule: path, message, suggestion
    section = report[report.index('#### [TF103]') : report.index('#### [TF504]')]
    assert (
        f'- `{T}_res-1_atlas-X_dseg.nii.gz`: `Out of order.` Suggested: '
        f'`{T}_atlas-X_res-1_dseg`' in section
    )
    assert f'- `{T}_res-2_atlas-X_dseg.nii.gz`: `Out of order.`' in section
    # Info is counted, not listed (unless asked)
    assert 'TF700' not in report
    assert '#### [TF700]' in markdown({**META, 'issues': ISSUES}, show_info=True)


def test_rule_texts_escape_html_outside_code(monkeypatch):
    """Rule prose with ``<label>`` outside code spans does not become an HTML tag."""
    rules = load_ruleset().rules
    texts = {'summary': 'Named <label>, or `<label>`.', 'fix': 'Write <b> and `tpl-<label>`.'}
    monkeypatch.setitem(rules, 'TF504', replace(rules['TF504'], **texts))
    report = markdown({'issues': [issue('TF504', 'LICENSE')]})
    assert 'Named &lt;label&gt;, or `<label>`.' in report
    assert '*How to fix it:* Write &lt;b&gt; and `tpl-<label>`.' in report


def test_json_form_gives_the_same_report():
    """Other programs pass the JSON of `tfmgr validate --format json`."""
    as_json = json.loads(render(ISSUES, 'json', META))
    assert markdown(as_json) == markdown({**META, 'issues': ISSUES})
    assert render(ISSUES, 'markdown', META) == markdown({**META, 'issues': ISSUES})


def test_not_checked():
    report = markdown(
        {**META, 'issues': []},
        not_checked=[(f'{T}_res-1_T1w.nii.gz', 'over 2 GB'), ('a.nii.gz', 'HTTP 404')],
    )
    assert report.startswith('**Validation passed**: 0 errors, 0 warnings')
    assert '2 files not checked.' in report.splitlines()[0]
    assert report.splitlines()[-3:] == [
        '',
        '- `a.nii.gz`: `HTTP 404`',
        f'- `{T}_res-1_T1w.nii.gz`: `over 2 GB`',
    ]
    assert '| Rule |' not in report
    assert markdown({**META, 'issues': []}) == report.splitlines()[0].split(' 2 files')[0]


def test_text_from_templates_cannot_add_markup():
    hostile = [
        issue(
            'TF103',
            'tpl-X_`x`_@evil.nii.gz',
            '<img src=x> @evil\n# heading',
            '[link](https://evil.example)',
        ),
        {
            'code': '[TF999](https://evil.example)',
            'slug': 'a|b',
            'severity': 'error',
            'message': 'x',
            'template': T,
        },
        {
            'code': 'TF504',
            'slug': 'missing-license-file',
            'severity': '<b>@evil</b>',
            'message': 'x',
            'template': T,
        },
    ]
    report = markdown({'issues': hostile}, not_checked={'z.nii.gz': '`` @evil <b>'})
    assert "- `tpl-X_'x'_@evil.nii.gz`: `<img src=x> @evil # heading` Suggested: " in report
    assert '`[link](https://evil.example)`' in report
    # An unknown code is no link, and cannot break the table
    assert '| `[TF999](https://evil.example)` `a\\|b` | error | 1 |' in report
    assert "- `z.nii.gz`: `'' @evil <b>`" in report
    for line in report.splitlines():
        # Outside code spans, nothing from the template is left
        outside = ''.join(line.split('`')[::2])
        assert 'evil' not in outside and '<img' not in outside and '<b>' not in outside


def test_long_fields_are_cut():
    report = markdown({'issues': [issue('TF504', 'LICENSE', 'x' * 5000)]})
    line = next(n for n in report.splitlines() if n.startswith('- `LICENSE`'))
    assert len(line) < 600
    assert line.endswith('...`')


def test_size_guard_cuts_every_list_alike():
    many = [
        issue('TF103', f'{T}_res-{n}_atlas-X_dseg.nii.gz', 'Out of order.') for n in range(5000)
    ]
    few = [issue('TF504', 'LICENSE', 'Missing.')]
    skipped = {f'{T}_res-{n}_T1w.nii.gz': 'over 2 GB' for n in range(3000)}
    full = markdown({'issues': many + few}, not_checked=skipped)
    assert len(full.encode()) < MAX_BYTES
    assert '... and' not in full

    limit = 64 * 1024
    report = markdown({'issues': many + few}, not_checked=skipped, max_bytes=limit)
    assert len(report.encode()) <= limit
    cut = [line for line in report.splitlines() if line.startswith('- ... and ')]
    assert len(cut) == 2  # TF103 and the files not checked; TF504 has one issue
    shown_103 = report.split('#### [TF504]')[0].count('`: `Out of order.`')
    assert f'- ... and {5000 - shown_103} more.' in cut
    assert '- `LICENSE`: `Missing.`' in report
    assert '### Not checked' in report
    # Every rule keeps its header and texts
    assert load_ruleset().rules['TF504'].summary in report


def test_size_guard_when_nothing_fits():
    issues = [issue(code, 'x') for code in ('TF103', 'TF504', 'TF301', 'TF340')]
    report = markdown({'issues': issues}, max_bytes=600)
    assert len(report.encode()) <= 600
    assert report.startswith('**Validation failed**')
    assert report.endswith('*The report was cut to fit.*')


@pytest.fixture
def template(tmp_path):
    root = tmp_path / T
    for path, content in template_files().items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content or '')
    return root


def test_cli_step_summary(template, tmp_path, monkeypatch):
    (template / 'LICENSE').unlink()
    summary = tmp_path / 'summary.md'
    summary.write_text('# Earlier step\n')
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    result = CliRunner().invoke(
        cli, ['validate', str(template), '--format', 'github', '--step-summary']
    )
    assert result.exit_code == 1
    assert result.output.startswith('::error file=')
    text = summary.read_text()
    assert text.startswith('# Earlier step\n**Validation failed**: 1 errors')
    assert f'#### [TF504]({DOCS}#tf504)' in text
    assert '- `LICENSE`: ' in text


def test_cli_step_summary_outside_actions(template, monkeypatch):
    monkeypatch.delenv('GITHUB_STEP_SUMMARY', raising=False)
    result = CliRunner().invoke(cli, ['validate', str(template), '--step-summary'])
    assert result.exit_code == 0
    assert 'GITHUB_STEP_SUMMARY is not set' in result.output
