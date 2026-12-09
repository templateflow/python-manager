"""The package ships every data file of its source tree."""

import configparser
import posixpath
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1]
SETUP_CFG = PACKAGE.parent / 'setup.cfg'


def _shipped(relpath, patterns):
    """Whether a ``package_data`` glob matches ``relpath`` (``*`` stays within a folder)."""
    return any(
        posixpath.dirname(relpath) == posixpath.dirname(pattern)
        and fnmatchcase(posixpath.basename(relpath), posixpath.basename(pattern))
        for pattern in patterns
    )


def test_package_data_covers_data_files():
    if not SETUP_CFG.is_file():
        pytest.skip('not a source checkout')
    config = configparser.ConfigParser()
    config.read(SETUP_CFG)
    patterns = config['options.package_data']['tfmanager'].split()
    data = sorted(
        path.relative_to(PACKAGE).as_posix()
        for path in PACKAGE.rglob('*')
        if path.is_file()
        and path.suffix not in {'.py', '.pyc'}
        and not {'tests', '__pycache__'} & set(path.relative_to(PACKAGE).parts)
    )
    assert data, 'no data files found'
    assert [path for path in data if not _shipped(path, patterns)] == []
