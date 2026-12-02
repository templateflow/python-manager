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
) -> subprocess.CompletedProcess:
    """Run ``cmd`` (no shell); raise :class:`CommandError` with its output if it fails."""
    full_env = {**os.environ, **env} if env else None
    proc = subprocess.run(  # noqa: S603
        list(cmd), capture_output=True, text=True, env=full_env, cwd=cwd, check=False
    )
    if check and proc.returncode != 0:
        output = (proc.stderr or proc.stdout or '').strip()
        raise CommandError(f'`{" ".join(cmd[:2])}` failed: {output}')
    return proc
