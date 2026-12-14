"""``tfmgr validate``."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from tfmanager.cli import cli
from tfmanager.tests.conftest import LABEL, template_files


@pytest.fixture
def template(tmp_path):
    root = tmp_path / f'tpl-{LABEL}'
    for path, content in template_files().items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content or '')
    return root


def test_valid(template):
    result = CliRunner().invoke(cli, ['validate', str(template)])
    assert result.exit_code == 0, result.output
    assert '0 errors, 0 warnings' in result.output


def test_errors_exit_1(template):
    (template / 'LICENSE').unlink()
    result = CliRunner().invoke(cli, ['validate', str(template), '--format', 'json'])
    assert result.exit_code == 1
    report = json.loads(result.output)
    assert report['summary']['error'] == 1
    assert report['issues'][0]['code'] == 'TF504'
    assert report['mode'] == 'strict'


def test_github_format(template):
    (template / f'tpl-{LABEL}_res-1_atlas-X_dseg.nii.gz').write_text('')
    result = CliRunner().invoke(cli, ['validate', str(template), '--format', 'github'])
    assert result.exit_code == 1
    assert (
        f'::error file=tpl-{LABEL}/tpl-{LABEL}_res-1_atlas-X_dseg.nii.gz,title=TF103::'
        in result.output
    )


def test_markdown_format(template):
    result = CliRunner().invoke(cli, ['validate', str(template), '--format', 'markdown'])
    assert result.output.startswith('**Validation passed**')


def test_markdown_links_rules(template):
    """Each rule of the Markdown report links to its anchor on the website's validation page."""
    (template / 'LICENSE').unlink()
    result = CliRunner().invoke(
        cli, ['validate', str(template), '--format', 'markdown', '--mode', 'strict']
    )
    assert result.output.startswith('**Validation failed**')
    assert '(https://www.templateflow.org/contributing/validation/#tf' in result.output
    assert '/docs/' not in result.output


def test_usage_error_exit_2(tmp_path):
    result = CliRunner().invoke(cli, ['validate', str(tmp_path / 'missing')])
    assert result.exit_code == 2


def test_no_template_exit_2(template, tmp_path):
    """A template under another name (a worktree, say) is refused, not passed unchecked."""
    other = template.rename(tmp_path / 'worktree')
    result = CliRunner().invoke(cli, ['validate', str(other)])
    assert result.exit_code == 2
    assert 'No template at' in result.output
    assert '0 errors' not in result.output
    # An Archive checkout whose templates are not installed still gets its own checks
    archive = tmp_path / 'archive'
    (archive / f'tpl-{LABEL}').mkdir(parents=True)
    (archive / '.gitmodules').write_text('')
    result = CliRunner().invoke(cli, ['validate', str(archive), '--format', 'json'])
    assert result.exit_code in (0, 1), result.output
    assert {i['code'][:4] for i in json.loads(result.output)['issues']} <= {'TF80'}
