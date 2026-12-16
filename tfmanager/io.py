"""Running external commands (git, gh)."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence


class CommandError(RuntimeError):
    """A command failed."""


def run_command(
    cmd: Sequence[str],
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike | None = None,
    check: bool = True,
    timeout: float | None = None,
    input: str | None = None,  # noqa: A002 (subprocess's name)
) -> subprocess.CompletedProcess:
    """Run ``cmd`` (no shell); raise :class:`CommandError` with its output if it fails.

    ``timeout`` (seconds) raises :class:`subprocess.TimeoutExpired` when exceeded;
    ``input`` is written to the command's standard input.
    """
    full_env = {**os.environ, **env} if env else None
    proc = subprocess.run(  # noqa: S603
        list(cmd),
        capture_output=True,
        text=True,
        env=full_env,
        cwd=cwd,
        check=False,
        timeout=timeout,
        input=input,
    )
    if check and proc.returncode != 0:
        output = (proc.stderr or proc.stdout or '').strip()
        raise CommandError(f'`{" ".join(cmd[:2])}` failed: {output}')
    return proc


def run_git(
    repo: str | os.PathLike,
    *args: str,
    input: bytes | None = None,  # noqa: A002 (subprocess's name)
    env: Mapping[str, str] | None = None,
) -> bytes:
    """Run ``git -C repo args`` (no shell) and return its standard output as bytes.

    Output stays binary, so that file names and file contents come back unchanged (use
    ``-z`` with listing commands). Raise :class:`CommandError` if git fails.
    """
    full_env = {**os.environ, **env} if env else None
    proc = subprocess.run(  # noqa: S603
        ['git', '-C', os.fspath(repo), *args],
        input=input,
        capture_output=True,
        env=full_env,
        check=False,
    )
    if proc.returncode != 0:
        output = proc.stderr.decode(errors='replace').strip()
        raise CommandError(f'`git {" ".join(args[:1])}` failed: {output}')
    return proc.stdout
