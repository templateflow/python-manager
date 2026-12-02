"""Directory trees never read outside the template."""

from __future__ import annotations

import os
import zipfile

from tfmanager.tree import DirectoryTree, ZipTree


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
