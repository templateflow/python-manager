"""``tfmgr generate``: the files written agree with what the validator expects."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from tfmanager.cli import cli
from tfmanager.generate import (
    Change,
    GenerateError,
    archive_outputs,
    pending,
    template_outputs,
    write_outputs,
)
from tfmanager.tests.conftest import ATLASES_TSV, LABEL, description, template_files
from tfmanager.tree import DirectoryTree
from tfmanager.validate import check_archive, validate_template

T = f'tpl-{LABEL}'
KEY = 'MD5E-s1--9dd4e461268c8034f5c8564e155c67a6.nii.gz'


def _write(root: Path, files: dict) -> Path:
    """Write a template: text files, and annex links for ``None``."""
    for path, content in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if content is None:
            os.symlink(f'.git/annex/objects/Xx/Yy/{KEY}/{KEY}', target)
        else:
            target.write_text(content)
    return root


def _generate(root: Path) -> list[Change]:
    outputs = template_outputs(DirectoryTree(root))
    changes = pending(root, outputs)
    write_outputs(root, outputs, changes)
    return changes


def _codes(root: Path) -> set[str]:
    return {i.code for i in validate_template(DirectoryTree(root), mode='strict')}


def test_valid_template_is_up_to_date(tmp_path):
    root = _write(tmp_path / T, template_files())
    assert pending(root, template_outputs(DirectoryTree(root))) == []


def test_atlas_descriptions(tmp_path):
    root = _write(tmp_path / T, template_files(**{'atlas-Smith2020_description.json': False}))
    (root / 'atlas-Old2000_description.json').write_text('{}')
    assert {'TF607'} <= _codes(root)
    assert _generate(root) == [
        Change('atlas-Old2000_description.json', 'delete'),
        Change('atlas-Smith2020_description.json', 'create'),
    ]
    assert 'TF607' not in _codes(root)
    assert _generate(root) == []

    # Without the atlases table, no description is generated
    (root / f'{T}_atlases.tsv').unlink()
    assert _generate(root) == [Change('atlas-Smith2020_description.json', 'delete')]


def test_cohorts(tmp_path):
    cohorts = {'1': {'age': [20, 40], 'units': 'years'}, '2': {'name': 'Older adults'}}
    desc = json.dumps(description(cohort=cohorts))
    root = _write(tmp_path / T, template_files(**{'template_description.json': desc}))
    assert _generate(root) == [
        Change(f'{T}_cohorts.json', 'create'),
        Change(f'{T}_cohorts.tsv', 'create'),
    ]
    assert 'TF410' not in _codes(root)
    assert 'Older adults' in (root / f'{T}_cohorts.tsv').read_text()

    (root / 'template_description.json').write_text(json.dumps(description()))
    assert _generate(root) == [
        Change(f'{T}_cohorts.json', 'delete'),
        Change(f'{T}_cohorts.tsv', 'delete'),
    ]


def test_malformed_cohorts(tmp_path):
    desc = json.dumps(description(cohort={'1': 'not a block'}))
    root = _write(tmp_path / T, template_files(**{'template_description.json': desc}))
    with pytest.raises(GenerateError, match='cohorts'):
        template_outputs(DirectoryTree(root))


def test_annexed_output_is_replaced(tmp_path):
    root = _write(tmp_path / T, template_files(**{'atlas-Smith2020_description.json': None}))
    assert DirectoryTree(root).is_annexed('atlas-Smith2020_description.json')
    assert _generate(root) == [Change('atlas-Smith2020_description.json', 'update')]
    assert not (root / 'atlas-Smith2020_description.json').is_symlink()
    assert not DirectoryTree(root).is_annexed('atlas-Smith2020_description.json')


def _archive(root: Path, versions: dict[str, str | None]) -> Path:
    for label, version in versions.items():
        desc = {'Identifier': label, 'Name': label}
        if version:
            desc['TemplateFlowVersion'] = version
        tpl = root / f'tpl-{label}'
        tpl.mkdir(parents=True)
        (tpl / 'template_description.json').write_text(json.dumps(desc))
    (root / 'dataset_description.json').write_text(
        '{"Name": "TemplateFlow", "TemplateFlowVersion": "1.0.0"}\n'
    )
    (root / '.gitmodules').write_text(
        ''.join(
            f'[submodule "tpl-{x}"]\n\tpath = tpl-{x}\n\turl = https://x/tpl-{x}\n'
            for x in versions
        )
    )
    return root


def _version(root: Path) -> str:
    content = archive_outputs(root)['dataset_description.json']
    return json.loads(content)['TemplateFlowVersion']


def test_archive_outputs(tmp_path):
    root = _archive(tmp_path, {'A': '2.0.0', 'B': None})
    outputs = archive_outputs(root)
    write_outputs(root, outputs, pending(root, outputs))
    assert 'TF801' not in {i.code for i in check_archive(root)}
    assert pending(root, archive_outputs(root)) == []
    desc = json.loads((root / 'dataset_description.json').read_text())
    assert desc['BIDSVersion'] == '1.11.0'
    assert desc['DatasetType'] == 'derivative'
    assert desc['TemplateFlowVersion'] == '1.0.0'


def test_archive_version_flips_last(tmp_path):
    root = _archive(tmp_path, {'A': '2.0.0', 'B': '1.0.0'})
    assert _version(root) == '1.0.0'
    (root / 'tpl-B' / 'template_description.json').write_text('{"TemplateFlowVersion": "2.0.0"}')
    assert _version(root) == '2.0.0'
    (root / 'tpl-B' / 'template_description.json').write_text('not JSON')
    assert _version(root) == '1.0.0'


def test_uninstalled_templates(tmp_path):
    root = _archive(tmp_path, {'A': '2.0.0'})
    (root / 'tpl-C').mkdir()
    (root / '.gitmodules').write_text(
        (root / '.gitmodules').read_text() + '[submodule "tpl-D"]\n\tpath = tpl-D\n\turl = x\n'
    )
    with pytest.raises(GenerateError, match='tpl-C, tpl-D'):
        archive_outputs(root)


def test_cli_template(tmp_path):
    root = _write(tmp_path / T, template_files(**{'atlas-Smith2020_description.json': False}))
    runner = CliRunner()
    result = runner.invoke(cli, ['generate', 'all', str(root), '--check'])
    assert (result.exit_code, result.output) == (
        1,
        'would create atlas-Smith2020_description.json\n',
    )
    assert not (root / 'atlas-Smith2020_description.json').exists()
    result = runner.invoke(cli, ['generate', 'atlases', str(root)])
    assert (result.exit_code, result.output) == (0, 'created atlas-Smith2020_description.json\n')
    result = runner.invoke(cli, ['generate', 'all', str(root), '--check'])
    assert (result.exit_code, result.output) == (0, 'Up to date.\n')
    result = runner.invoke(cli, ['generate', 'templates', str(root)])
    assert result.exit_code == 2


def test_cli_archive(tmp_path):
    root = _archive(tmp_path, {'A': '2.0.0'})
    (root / 'tpl-A' / 'tpl-A_atlases.tsv').write_text(ATLASES_TSV)
    runner = CliRunner()
    result = runner.invoke(cli, ['generate', 'atlases', str(root)])
    assert (result.exit_code, result.output) == (
        0,
        'created tpl-A/atlas-Smith2020_description.json\n',
    )
    result = runner.invoke(cli, ['generate', 'all', str(root)])
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        'updated dataset_description.json',
        'created templates.tsv',
    ]
    result = runner.invoke(cli, ['generate', 'all', str(root), '--check'])
    assert (result.exit_code, result.output) == (0, 'Up to date.\n')
