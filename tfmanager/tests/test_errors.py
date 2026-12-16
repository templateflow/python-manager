"""Exit codes and messages of tfmgr's errors (``tfmanager.errors``)."""

from __future__ import annotations

import errno

import click
import pytest
from click.testing import CliRunner

from tfmanager import errors
from tfmanager.cli import cli
from tfmanager.io import CommandError


@pytest.fixture
def logs(tmp_path, monkeypatch):
    folder = tmp_path / 'logs'
    monkeypatch.setenv('TFMGR_LOG_DIR', str(folder))
    monkeypatch.delenv('TFMGR_DEBUG', raising=False)
    return folder


def _group(exc: BaseException) -> click.Group:
    @click.group(cls=errors.Group)
    def main():
        pass

    @main.command()
    @click.option('--gin-token')
    def fail(gin_token):
        raise exc

    return main


@pytest.mark.parametrize(
    ('exc', 'code', 'text'),
    [
        (errors.UserError('README.md is missing', fix='write one'), 1, 'To fix it: write one'),
        (errors.UsageError('no template'), 2, 'Error: no template'),
        (errors.EnvironmentProblem('gh is not logged in'), 3, 'gh is not logged in'),
        (errors.RemoteError('GIN is down'), 4, 'run the same command again later'),
        (CommandError('`git push` failed: Could not resolve host: github.com'), 4, 'git push'),
        (CommandError('`git push` failed: Permission denied (publickey).'), 3, 'publickey'),
        (OSError(errno.ENOSPC, 'No space left on device'), 3, 'No space left'),
    ],
)
def test_known_errors(logs, exc, code, text):
    result = CliRunner().invoke(_group(exc), ['fail'])
    assert result.exit_code == code
    assert text in result.output
    assert 'Traceback' not in result.output
    assert not logs.exists()


def test_internal_error_is_logged(logs):
    result = CliRunner().invoke(
        _group(ValueError('unexpected')), ['fail', '--gin-token', 'secret']
    )
    assert result.exit_code == errors.INTERNAL
    assert 'internal error: ValueError: unexpected' in result.output
    assert 'Traceback' not in result.output
    (log,) = logs.iterdir()
    assert str(log) in result.output
    text = log.read_text()
    assert 'Traceback' in text and 'ValueError: unexpected' in text
    assert 'secret' not in text


def test_debug_prints_the_traceback(logs, monkeypatch):
    monkeypatch.setenv('TFMGR_DEBUG', '1')
    result = CliRunner().invoke(_group(KeyError('x')), ['fail'])
    assert result.exit_code == errors.INTERNAL
    assert 'Traceback' in result.output


def test_unwritable_log_prints_the_traceback(tmp_path, monkeypatch):
    blocker = tmp_path / 'file'
    blocker.write_text('')
    monkeypatch.setenv('TFMGR_LOG_DIR', str(blocker / 'logs'))
    result = CliRunner().invoke(_group(ValueError('unexpected')), ['fail'])
    assert result.exit_code == errors.INTERNAL
    assert 'Traceback' in result.output


def test_click_errors_pass_through(logs):
    assert CliRunner().invoke(cli, ['validate', '--mode', 'nope']).exit_code == 2
    assert CliRunner().invoke(cli, ['nope']).exit_code == 2
    assert CliRunner().invoke(cli, ['--version']).exit_code == 0


def test_uncaught_error_of_a_command(logs, tmp_path):
    """A command without its own handling: exit code 70 and a log, not a traceback."""
    result = CliRunner().invoke(cli, ['metadata', 'X', 'Name', '--path', str(tmp_path)])
    assert result.exit_code == errors.INTERNAL
    assert 'internal error: FileNotFoundError' in result.output
    assert len(list(logs.iterdir())) == 1


def test_validate_keeps_exit_code_2(logs, tmp_path, monkeypatch):
    import tfmanager.validate

    def broken(*args, **kwargs):
        raise RuntimeError('boom')

    monkeypatch.setattr(tfmanager.validate, 'validate_path', broken)
    result = CliRunner().invoke(cli, ['validate', str(tmp_path)])
    assert result.exit_code == 2
    assert 'tfmgr validate: internal error: RuntimeError: boom' in result.output
    assert len(list(logs.iterdir())) == 1
