"""Reading a git-annex branch with git alone."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tfmanager.annex import (
    gin_object_url,
    key_checksum,
    key_from_target,
    parse_key,
    read_annex_branch,
)
from tfmanager.annex import remote as remote_module
from tfmanager.io import run_git
from tfmanager.tree import GitTree

CONTENT = b'\x1f\x8b fake nifti' * 50
MD5 = hashlib.md5(CONTENT).hexdigest()  # noqa: S324
KEY = f'MD5E-s{len(CONTENT)}--{MD5}.nii.gz'
NOURL_KEY = 'MD5E-s10--0123456789abcdef0123456789abcdef.nii.gz'
TWIN_KEY = 'MD5E-s11--0123456789abcdef0123456789abcdee.nii.gz'
REMOTE_LOG = (
    'b4ba autoenable=true externaltype=osf name=osf-storage node=grxq5 type=external '
    'timestamp=1779969956s\n'
    'f333 autoenable=true location=https://gin.g-node.org/someone/tpl-Sub name=gin-src '
    'type=git timestamp=1711458903s\n'
    'e111 location=file:///etc name=local type=git timestamp=1711458903s\n'
    'a222 location=https://gin.g-node.org/old/tpl-Sub name=gone type=git '
    'timestamp=1711458903s\n'
    'a222 location=https://example.org/moved name=gone type=git timestamp=1711458999s\n'
)


def write_branch(repo: Path, files: dict[str, str], ref: str = 'refs/heads/git-annex') -> None:
    """Commit ``files`` as the only content of ``ref`` (a git-annex branch, by hand)."""
    work = repo.parent / f'{repo.name}-annex-branch'
    for path, text in files.items():
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_text(text)
    env = {
        'GIT_DIR': str(repo / '.git'),
        'GIT_WORK_TREE': str(work),
        'GIT_INDEX_FILE': str(repo / '.git' / 'annex-index'),
    }
    run_git(work, 'add', '-A', env=env)
    tree = run_git(work, 'write-tree', env=env).decode().strip()
    commit = run_git(work, 'commit-tree', tree, '-m', 'annex', env=env).decode().strip()
    run_git(repo, 'update-ref', ref, commit)
    shutil.rmtree(work)


@pytest.fixture
def dataset(tmp_path, git):
    """A dataset as git sees it: annex links, and a git-annex branch."""
    repo = tmp_path / 'tpl-Sub'
    repo.mkdir()
    git(repo, 'init', '-q', '-b', 'main')
    (repo / 'template_description.json').write_text('{"Identifier": "Sub"}')
    os.symlink(f'.git/annex/objects/Ab/Cd/{KEY}/{KEY}', repo / 'tpl-Sub_T1w.nii.gz')
    os.makedirs(repo / 'cohort-1')
    os.symlink(
        f'../.git/annex/objects/Ef/Gh/{NOURL_KEY}/{NOURL_KEY}',
        repo / 'cohort-1' / 'tpl-Sub_cohort-1_T2w.nii.gz',
    )
    git(repo, 'add', '-A')
    git(repo, 'commit', '-q', '-m', 'init')
    web = '1700000000s 1 https://good.example.org/same.nii.gz\n'
    write_branch(
        repo,
        {
            f'a12/b34/{KEY}.log.web': (
                '1700000000s 1 https://good.example.org/t1w.nii.gz\n'
                '1700000000s 1 http://insecure.example.org/t1w.nii.gz\n'
            ),
            f'a12/b35/{KEY}.log': '1700000000s 1 f333\n',
            # Two keys whose logs are the same blob
            f'c12/d34/{NOURL_KEY}.log.web': web,
            f'c12/d35/{TWIN_KEY}.log.web': web,
            'e12/f34/not-a-key.log.web': web,
            'remote.log': REMOTE_LOG,
        },
    )
    return repo


def test_read_annex_branch(dataset):
    info = read_annex_branch(dataset)
    assert info.urls == {
        KEY: ['https://good.example.org/t1w.nii.gz'],
        NOURL_KEY: ['https://good.example.org/same.nii.gz'],
        TWIN_KEY: ['https://good.example.org/same.nii.gz'],
    }
    assert info.osf_nodes == ['grxq5']
    # file:// locations are not GIN, and a remote that moved off GIN no longer counts
    assert info.gin_repos == ['https://gin.g-node.org/someone/tpl-Sub']


def test_read_annex_branch_of_a_clone(dataset, git):
    git(dataset, 'update-ref', 'refs/remotes/origin/git-annex', 'refs/heads/git-annex')
    git(dataset, 'update-ref', '-d', 'refs/heads/git-annex')
    assert read_annex_branch(dataset).urls == {}
    with pytest.raises(ValueError, match='not a git reference'):
        read_annex_branch(dataset, '--output=/tmp/x')
    info = read_annex_branch(dataset, 'refs/remotes/origin/git-annex')
    assert info.gin_repos == ['https://gin.g-node.org/someone/tpl-Sub']


def test_large_logs_are_skipped(dataset, monkeypatch):
    monkeypatch.setattr(remote_module, 'MAX_LOG_BYTES', 100)
    info = read_annex_branch(dataset)
    assert set(info.urls) == {NOURL_KEY, TWIN_KEY}  # remote.log and KEY's log are longer
    assert info.gin_repos == []


def test_git_is_hardened(dataset, tmp_path):
    with pytest.raises(subprocess.CalledProcessError):
        remote_module.git('clone', '--quiet', f'file://{dataset}', str(tmp_path / 'clone'))
    with pytest.raises(subprocess.CalledProcessError):
        remote_module.git('clone', '--quiet', str(dataset), str(tmp_path / 'clone2'))


def test_keys_of_a_git_tree(dataset):
    tree = GitTree(dataset, 'main')
    keys = {path: key_from_target(tree.link_target(path)) for path in tree.files()}
    assert keys == {
        'cohort-1/tpl-Sub_cohort-1_T2w.nii.gz': NOURL_KEY,
        'template_description.json': None,
        'tpl-Sub_T1w.nii.gz': KEY,
    }
    assert parse_key(KEY).size == len(CONTENT)


@pytest.mark.annex
def test_real_git_annex(tmp_path, git):
    """The formats written by git-annex: links, web logs and the objects' layout."""
    if shutil.which('git-annex') is None:
        pytest.skip('git-annex is not installed')
    repo = tmp_path / 'tpl-Real'
    repo.mkdir()
    git(repo, 'init', '-q', '-b', 'main')
    git(repo, 'annex', 'init', '-q', 'test')
    (repo / '.gitattributes').write_text('* annex.backend=MD5E\n')
    (repo / 'tpl-Real_T1w.nii.gz').write_bytes(CONTENT)
    git(repo, 'annex', 'add', '-q', '--force-large', 'tpl-Real_T1w.nii.gz')
    git(repo, 'add', '.gitattributes')
    git(repo, 'commit', '-q', '-m', 'add')
    key = key_from_target(GitTree(repo, 'main').link_target('tpl-Real_T1w.nii.gz'))
    assert key == KEY
    assert key_checksum(key) == ('md5', MD5, len(CONTENT))
    git(repo, 'annex', 'registerurl', key, 'https://good.example.org/t1w.nii.gz')
    (tmp_path / 'store').mkdir()
    git(
        repo,
        'annex',
        'initremote',
        '-q',
        'store',
        'type=directory',
        f'directory={tmp_path / "store"}',
        'encryption=none',
    )
    info = read_annex_branch(repo)
    assert info.urls == {key: ['https://good.example.org/t1w.nii.gz']}
    assert info.gin_repos == []
    hashdir = git(repo, 'annex', 'examinekey', '--format=${hashdirlower}', key).strip()
    url = gin_object_url('https://gin.g-node.org/someone/tpl-Real', key)
    assert url == f'https://gin.g-node.org/someone/tpl-Real/annex/objects/{hashdir}{key}/{key}'
