"""Directory trees never read outside the template."""

from __future__ import annotations

import os
import zipfile

import pytest

from tfmanager import tree as tree_module
from tfmanager.io import CommandError, run_git
from tfmanager.tree import DirectoryTree, GitTree, ZipTree


def test_symlinks_are_not_followed(tmp_path):
    secret = tmp_path / 'secret.txt'
    secret.write_text('do not read')
    tpl = tmp_path / 'tpl-X'
    (tpl / '.git' / 'annex' / 'objects' / 'ab').mkdir(parents=True)
    (tpl / 'template_description.json').write_text('{}')
    os.symlink(secret, tpl / 'LICENSE')
    os.symlink(tmp_path, tpl / 'docs')
    target = tpl / '.git' / 'annex' / 'objects' / 'ab' / 'MD5E-s1--x.nii.gz'
    target.write_bytes(b'x')
    os.symlink(os.path.relpath(target, tpl), tpl / 'tpl-X_res-1_T1w.nii.gz')

    tree = DirectoryTree(tpl)
    assert sorted(tree.files()) == ['template_description.json', 'tpl-X_res-1_T1w.nii.gz']
    assert tree.read_bytes('LICENSE') is None
    assert tree.is_annexed('tpl-X_res-1_T1w.nii.gz')
    assert tree.read_bytes('tpl-X_res-1_T1w.nii.gz') is None
    assert tree.local_path('tpl-X_res-1_T1w.nii.gz') is None
    assert DirectoryTree(tpl, trusted=True).local_path('tpl-X_res-1_T1w.nii.gz') == target


def test_zip_tree(tmp_path):
    archive = tmp_path / 'skel.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('tpl-X/template_description.json', '{"Identifier": "X"}')
        z.writestr('tpl-X/tpl-X_res-1_T1w.nii.gz', '')
        z.writestr('tpl-Y/LICENSE', 'x')
    trees = ZipTree.templates(archive)
    assert [t.name for t in trees] == ['tpl-X', 'tpl-Y']
    assert trees[0].is_annexed('tpl-X_res-1_T1w.nii.gz')
    assert not trees[0].is_annexed('template_description.json')
    assert trees[0].read_text('template_description.json') == '{"Identifier": "X"}'


KEY = 'MD5E-s1--9dd4e461268c8034f5c8564e155c67a6.nii.gz'


def _repo(tmp_path, git):
    """A template repository: text, an executable, annexed files (locked and unlocked), a
    symlink that is not annexed and a submodule."""
    tpl = tmp_path / 'tpl-X'
    (tpl / 'scripts').mkdir(parents=True)
    git(tpl, 'init', '-q')
    (tpl / '.gitattributes').write_text('* annex.largefiles=nothing\n')
    (tpl / 'template_description.json').write_text('{"Identifier": "X"}')
    (tpl / 'scripts' / 'run.sh').write_text('#!/bin/sh\n')
    (tpl / 'scripts' / 'run.sh').chmod(0o755)
    os.symlink(f'.git/annex/objects/Xx/Yy/{KEY}/{KEY}', tpl / 'tpl-X_res-1_T1w.nii.gz')
    (tpl / 'tpl-X_res-2_T1w.nii.gz').write_text(f'/annex/objects/{KEY}\n')
    os.symlink('template_description.json', tpl / 'tpl-X_res-1_T1w.json')
    git(tpl, 'add', '-A')
    git(tpl, 'commit', '-q', '-m', 'first')
    head = git(tpl, 'rev-parse', 'HEAD').strip()
    git(tpl, 'update-index', '--add', '--cacheinfo', f'160000,{head},sub')
    git(tpl, 'commit', '-q', '-m', 'submodule')
    return tpl


def test_git_tree(tmp_path, git):
    tpl = _repo(tmp_path, git)
    tree = GitTree(tpl)
    assert tree.name == 'tpl-X'
    assert list(tree.files()) == [
        '.gitattributes',
        'scripts/run.sh',
        'template_description.json',
        'tpl-X_res-1_T1w.nii.gz',
        'tpl-X_res-2_T1w.nii.gz',
    ]
    assert not tree.exists('tpl-X_res-1_T1w.json')
    assert not tree.exists('sub')
    assert tree.is_annexed('tpl-X_res-1_T1w.nii.gz')
    assert tree.is_annexed('tpl-X_res-2_T1w.nii.gz')
    assert not tree.is_annexed('template_description.json')
    assert tree.read_bytes('tpl-X_res-1_T1w.nii.gz') is None
    assert tree.read_text('template_description.json') == '{"Identifier": "X"}'
    assert tree.read_bytes('missing') is None


def test_local_path(tmp_path, git):
    """Only files whose content is here have a local path (never an annex pointer)."""
    tpl = _repo(tmp_path, git)
    checkout = DirectoryTree(tpl, trusted=True)
    assert checkout.local_path('template_description.json') == tpl / 'template_description.json'
    assert checkout.local_path('tpl-X_res-2_T1w.nii.gz') is None  # unlocked, no content
    assert checkout.local_path('tpl-X_res-1_T1w.nii.gz') is None  # locked, no content
    (tpl / 'tpl-X_res-2_T1w.nii.gz').write_bytes(b'\x1f\x8b content')  # unlocked, content
    assert checkout.local_path('tpl-X_res-2_T1w.nii.gz') == tpl / 'tpl-X_res-2_T1w.nii.gz'


def test_git_tree_matches_checkout(tmp_path, git):
    tpl = _repo(tmp_path, git)
    checkout, tree = DirectoryTree(tpl), GitTree(tpl)
    (tpl / 'sub').mkdir()
    assert list(checkout.files()) == list(tree.files())
    for path in tree.files():
        assert checkout.is_annexed(path) == tree.is_annexed(path), path
        assert checkout.read_bytes(path) == tree.read_bytes(path), path


def test_git_tree_reads_commits(tmp_path, git, monkeypatch):
    tpl = _repo(tmp_path, git)
    (tpl / 'template_description.json').write_text('{"Identifier": "X", "Name": "X"}')
    git(tpl, 'commit', '-q', '-am', 'second')
    (tpl / 'template_description.json').write_text('not committed')
    assert GitTree(tpl, 'HEAD~1').read_text('template_description.json') == '{"Identifier": "X"}'
    assert GitTree(tpl, 'HEAD', name='tpl-Y').name == 'tpl-Y'
    monkeypatch.setattr(tree_module, 'MAX_TEXT_BYTES', 20)
    assert GitTree(tpl).read_bytes('template_description.json') is None


def test_git_tree_memory(tmp_path, git, monkeypatch):
    """Small files are read ahead up to MAX_CACHE_BYTES; others are read and not kept."""
    tpl = tmp_path / 'tpl-X'
    tpl.mkdir()
    git(tpl, 'init', '-q')
    sizes = {'a.json': 10, 'b.json': 20, 'c.json': 30, 'big.tsv': 80, 'bigger.tsv': 90}
    (tpl / 'huge.txt').write_text('h' * 95)  # over MAX_TEXT_BYTES (90 below): never read
    for name, size in sizes.items():
        (tpl / name).write_text(name[0] * size)
    (tpl / 'pointer.nii.gz').write_text('/annex/objects/' + 'x' * 5000)  # too long
    git(tpl, 'add', '-A')
    # A link whose target is too long to be an annex link
    target = run_git(
        tpl, 'hash-object', '-w', '--stdin', input=b'.git/annex/objects/' + b'x' * 5000
    )
    git(tpl, 'update-index', '--add', '--cacheinfo', f'120000,{target.decode().strip()},long')
    git(tpl, 'commit', '-q', '-m', 'files')

    calls = []

    def counted(repo, *args, **kwargs):
        calls.append(args[0])
        return run_git(repo, *args, **kwargs)

    monkeypatch.setattr(tree_module, 'run_git', counted)
    monkeypatch.setattr(tree_module, 'MAX_TEXT_BYTES', 90)
    tree = GitTree(tpl)
    assert not tree.exists('long')
    assert not tree.is_annexed('pointer.nii.gz')

    # Everything fits: one read of git for every file
    calls.clear()
    assert {name: len(tree.read_bytes(name)) for name in sizes} == sizes
    assert calls == ['cat-file']
    assert tree.read_bytes('huge.txt') is None
    assert sum(map(len, tree._blobs.values())) == sum(sizes.values())

    monkeypatch.setattr(tree_module, 'MAX_CACHE_BYTES', 100)
    tree = GitTree(tpl)
    assert tree.read_text('bigger.tsv') == 'b' * 90  # kept, with a.json: 100 bytes
    assert sum(map(len, tree._blobs.values())) == 100
    calls.clear()
    assert tree.read_text('a.json') == 'a' * 10
    assert calls == []
    for name, size in sizes.items():
        assert tree.read_text(name) == name[0] * size
    assert sum(map(len, tree._blobs.values())) == 100


def test_run_git(tmp_path, git):
    tpl = _repo(tmp_path, git)
    assert (
        run_git(tpl, 'cat-file', '-p', 'HEAD:template_description.json') == b'{"Identifier": "X"}'
    )
    with pytest.raises(CommandError, match='git rev-parse'):
        run_git(tmp_path, 'rev-parse', 'HEAD')
