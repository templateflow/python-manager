"""I/O support."""
from typing import Mapping


def run_command(
    cmd: str,
    env: Mapping[str, str] = None,
    cwd: str = None,
    capture_output: bool = True,
) -> str:
    """
    Run prepared behave command in shell and return its output.

    :param cmd: Well-formed behave command to run.
    :return: Command output as string.
    """
    import os
    from subprocess import run

    if env:
        _env = dict(os.environ)
        _env.update(env)
        env = _env

    proc = run(cmd, capture_output=capture_output, shell=True, env=env, cwd=cwd,)
    return proc
