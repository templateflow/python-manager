"""Errors of ``tfmgr`` and their exit codes.

Every command exits with one of these codes:

====  ============================================================================
Code  Meaning
====  ============================================================================
0     Success.
1     A problem the user can fix: the message says what to change (for example,
      errors in a template).
2     Usage: the arguments or options are wrong.
3     Environment: a tool is missing or too old, credentials are missing or refused,
      the disk is full.
4     A remote service (GitHub, GIN) failed or could not be reached: run again later.
70    Internal error, a bug of tfmgr: the traceback is written to a log file, whose
      path is printed.
====  ============================================================================

``tfmgr validate`` keeps its own codes: 1 when it finds errors, 2 on usage and internal
errors (its internal errors are logged too).

>>> worst([OK, REMOTE, USER])
1
>>> worst([REMOTE, ENVIRONMENT])
3
>>> worst([])
0
>>> classify('fatal: unable to access ...: Could not resolve host: github.com')
<class 'tfmanager.errors.RemoteError'>
>>> classify('git@gin.g-node.org: Permission denied (publickey).')
<class 'tfmanager.errors.EnvironmentProblem'>
>>> classify('something else') is None
True
"""

from __future__ import annotations

import datetime
import errno
import os
import platform
import re
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

import click

OK = 0
USER = 1
USAGE = 2
ENVIRONMENT = 3
REMOTE = 4
INTERNAL = 70

#: Codes from the least to the most severe: a problem of the environment comes before
#: a failed remote service (retrying does not help until the environment is fixed).
_SEVERITY = (OK, REMOTE, USER, ENVIRONMENT, USAGE, INTERNAL)
ISSUES = 'https://github.com/templateflow/python-manager/issues'


class TfmgrError(Exception):
    """An error reported in one message (and how to fix it), with its exit code."""

    exit_code = USER

    def __init__(self, message: str, fix: str | None = None):
        super().__init__(message)
        self.fix = fix


class UserError(TfmgrError):
    """The user can fix it (exit code 1)."""

    exit_code = USER


class UsageError(TfmgrError):
    """Wrong arguments or options (exit code 2)."""

    exit_code = USAGE


class EnvironmentProblem(TfmgrError):
    """A tool, a credential, the disk (exit code 3)."""

    exit_code = ENVIRONMENT


class RemoteError(TfmgrError):
    """GitHub or GIN failed or could not be reached: worth retrying (exit code 4)."""

    exit_code = REMOTE


def worst(codes: Iterable[int]) -> int:
    """The most severe of exit codes (``OK`` if there are none)."""
    return max(codes, key=lambda code: _SEVERITY.index(code), default=OK)


#: Messages of commands (git, git-annex, gh, ssh) that tell what failed
_REMOTE = re.compile(
    r'Could not resolve host|Temporary failure in name resolution|Name or service not known'
    r'|Connection (?:timed out|refused|reset|closed)|Operation timed out|timed out'
    r'|Network is unreachable|No route to host|the remote end hung up unexpectedly'
    r'|RPC failed|early EOF|TLS|SSL_|HTTP (?:5\d\d|429)|\b50[234]\b|Service Unavailable'
    r'|Bad Gateway|Internal Server Error',
    re.I,
)
_ENVIRONMENT = re.compile(
    r'Permission denied \(publickey|Host key verification failed|Authentication failed'
    r'|Bad credentials|HTTP 40[13]\b|could not read (?:Username|Password)'
    r'|terminal prompts disabled|without `?workflow`? scope|gh auth login'
    r'|No space left on device|Disk quota exceeded|Read-only file system',
    re.I,
)


def classify(message: str) -> type[TfmgrError] | None:
    """The error class a command's failure message points to, if it is recognized."""
    if re.search(r'rate limit', message, re.I):
        return RemoteError
    if _ENVIRONMENT.search(message):
        return EnvironmentProblem
    if _REMOTE.search(message):
        return RemoteError
    return None


def from_exception(exc: BaseException, context: str = '') -> TfmgrError | None:
    """A :class:`TfmgrError` for a failure that is not a bug of tfmgr, else ``None``.

    Failed commands (git, git-annex, gh, DataLad) are recognized by their messages; a full
    disk or a folder without write permission by their ``errno``.
    """
    if isinstance(exc, TfmgrError):
        return exc
    prefix = f'{context}: ' if context else ''
    if isinstance(exc, OSError) and exc.errno in (
        errno.ENOSPC,
        errno.EDQUOT,
        errno.EACCES,
        errno.EPERM,
        errno.EROFS,
    ):
        return EnvironmentProblem(f'{prefix}{exc}')
    kind = classify(str(exc))
    if kind is not None:
        return kind(f'{prefix}{exc}')
    return None


def log_dir() -> Path:
    """Where internal errors are logged (``$TFMGR_LOG_DIR``, or the user's log folder)."""
    if os.getenv('TFMGR_LOG_DIR'):
        return Path(os.environ['TFMGR_LOG_DIR'])
    try:
        from platformdirs import user_log_dir
    except ImportError:  # platformdirs comes with tfmanager[add]
        return Path(tempfile.gettempdir()) / 'tfmanager-logs'
    return Path(user_log_dir('tfmanager'))


_SECRET_OPTION = re.compile(r'^--?[\w-]*(?:token|password|secret)[\w-]*', re.I)


def redact(argv: Sequence[str]) -> list[str]:
    """The command line, without the values of options that carry secrets.

    >>> redact(['add', 'X', '--gin-token', 'abc', '--gh-token=def', '--path', 'p'])
    ['add', 'X', '--gin-token', '***', '--gh-token=***', '--path', 'p']
    """
    out, hide = [], False
    for arg in argv:
        if hide:
            out.append('***')
            hide = False
        elif _SECRET_OPTION.match(arg):
            name, sep, _ = arg.partition('=')
            out.append(f'{name}=***' if sep else arg)
            hide = not sep
        else:
            out.append(arg)
    return out


def write_log(exc: BaseException) -> Path | None:
    """Write the traceback of ``exc`` to a new log file; ``None`` if it cannot be written."""
    from . import __version__

    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    lines = [
        f'tfmanager {__version__}, Python {platform.python_version()}, {platform.platform()}',
        f'Command: tfmgr {" ".join(redact(sys.argv[1:]))}',
        '',
        *traceback.format_exception(exc),
    ]
    try:
        folder = log_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'tfmgr-{stamp}-{os.getpid()}.log'
        path.write_text('\n'.join(line.rstrip('\n') for line in lines) + '\n')
    except OSError:
        return None
    return path


def report_internal(
    exc: BaseException, echo: Callable[..., None] = click.echo, what: str = 'tfmgr'
) -> None:
    """Tell the user about a bug: a short message and the path of its log file."""
    path = write_log(exc)
    echo(f'{what}: internal error: {type(exc).__name__}: {exc}', err=True)
    if path is None or os.getenv('TFMGR_DEBUG'):
        echo(''.join(traceback.format_exception(exc)).rstrip(), err=True)
    if path is not None:
        echo(f'The details are in {path}.', err=True)
    echo(f'Please report this at {ISSUES}, with that file attached.', err=True)


def report(exc: TfmgrError, echo: Callable[..., None] = click.echo) -> None:
    """Print an error the user can act on (no traceback)."""
    echo(f'Error: {exc}', err=True)
    if exc.fix:
        echo(f'To fix it: {exc.fix}', err=True)
    if exc.exit_code == REMOTE:
        echo('This looks temporary: run the same command again later.', err=True)


class Group(click.Group):
    """A command group that turns exceptions into messages and exit codes.

    :class:`TfmgrError` prints its message and exits with its code; failures of commands
    recognized by :func:`from_exception` too; anything else is an internal error (exit
    code 70), logged to a file. Click's own exits and errors pass through. Set
    ``TFMGR_DEBUG=1`` to also print the traceback.
    """

    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except (click.exceptions.Exit, click.ClickException, click.Abort):
            raise
        except Exception as exc:  # noqa: BLE001 (the last line of defense)
            known = from_exception(exc)
            if known is not None:
                report(known)
                if os.getenv('TFMGR_DEBUG'):
                    click.echo(''.join(traceback.format_exception(exc)).rstrip(), err=True)
                ctx.exit(known.exit_code)
            report_internal(exc)
            ctx.exit(INTERNAL)
