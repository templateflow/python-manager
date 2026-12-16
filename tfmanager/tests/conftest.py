"""Fixtures: a small template that follows every TemplateFlow 2.0 rule."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import urllib.request
from pathlib import Path

import pytest

from tfmanager.io import run_git
from tfmanager.tables import dump_json
from tfmanager.tree import MappingTree

LABEL = 'Test'
#: The legacy skeleton of the Archive (python-client, 2026-12-01), before TemplateFlow 2.0
SKELETON_SHA = '597b047fe7264923c9ce768216056c22c848e367'
#: The v2 skeleton of the Archive (python-client, 2026-12-03), before TemplateFlow 2.0
SKELETON_V2_SHA = '45755e57ac4cd44727de31041760c47af8dc506b'
SKELETON_V2_MD5 = 'cfb9f247ea8a56a4693e6662d05a3e24'
README = (
    '# The Test template\n\n'
    'An unbiased average of the T1-weighted images of 20 healthy adults (10 female, aged '
    '20 to 40 years), registered with symmetric diffeomorphic normalization over five '
    'iterations of template building. Images were bias-field corrected and skull-stripped '
    'before averaging. The atlas was manually delineated on the final average by two '
    'raters. Not a real template: it exists to test the TemplateFlow validator.\n'
)
LICENSE = 'SPDX-License-Identifier: CC-BY-4.0\n\nCreative Commons Attribution 4.0 International\n'


def description(**changes) -> dict:
    desc = {
        'Identifier': LABEL,
        'Name': 'A template to test the validator',
        'Authors': ['Esteban O', 'Alemán-Gómez Y'],
        'Curators': ['Ciric R'],
        'License': 'CC-BY-4.0',
        'ReferencesAndLinks': ['https://doi.org/10.1038/s41592-022-01681-2'],
        'RRID': 'RRID:SCR_008796',
        'Species': 'Homo sapiens',
        'BIDSVersion': '1.11.0',
        'TemplateFlowVersion': '2.0.0',
        'res': {
            '1': {'zooms': [1.0, 1.0, 1.0], 'shape': [10, 12, 10], 'origin': [-5.0, -6.0, -5.0]},
            '2': {'zooms': [2.0, 2.0, 2.0], 'shape': [5, 6, 5], 'origin': [-5.0, -6.0, -5.0]},
        },
    }
    desc.update(changes)
    return {k: v for k, v in desc.items() if v is not None}


ATLASES_TSV = (
    'atlas_id\tname\tlicense\tdescription\tauthors\treferences_and_links\tspecies\tsample_size\treadme\n'
    'atlas-Smith2020\tThe Smith atlas\tCC0-1.0\tA test atlas\t["Smith J"]\t'
    '["https://doi.org/10.1000/xyz"]\tHomo sapiens\t20\tdocs/atlases/Smith2020.md\n'
)


def template_files(**overrides) -> dict:
    """``{path: content}`` of the test template (``None`` marks annexed images)."""
    from tfmanager.generate import atlas_descriptions
    from tfmanager.tables import read_tsv

    files = {
        'template_description.json': dump_json(description()),
        'LICENSE': LICENSE,
        'README.md': README,
        'CHANGES': '2.0.0: first release\n',
        f'tpl-{LABEL}_res-1_T1w.nii.gz': None,
        f'tpl-{LABEL}_res-2_T1w.nii.gz': None,
        f'tpl-{LABEL}_res-1_desc-brain_mask.nii.gz': None,
        f'tpl-{LABEL}_res-1_label-GM_probseg.nii.gz': None,
        f'tpl-{LABEL}_atlas-Smith2020_res-1_dseg.nii.gz': None,
        f'tpl-{LABEL}_atlas-Smith2020_res-2_dseg.nii.gz': None,
        f'tpl-{LABEL}_atlas-Smith2020_dseg.tsv': (
            'index\tname\tcolor\n1\tLeft thing\t#ff0000\n2\tRight thing\t#00ff00\n'
        ),
        f'tpl-{LABEL}_hemi-L_den-32k_midthickness.surf.gii': None,
        f'tpl-{LABEL}_hemi-L_den-32k_sulc.shape.gii': None,
        f'tpl-{LABEL}_from-MNI152NLin6Asym_mode-image_xfm.h5': None,
        f'tpl-{LABEL}_atlases.tsv': ATLASES_TSV,
        'docs/atlases/Smith2020.md': '# Smith 2020\n\nManual delineation.\n',
        '.datalad/config': '[datalad "dataset"]\n',
        '.gitattributes': '* annex.backend=MD5E\n',
    }
    files.update(atlas_descriptions(read_tsv(ATLASES_TSV)))
    files.update(overrides)
    return {k: v for k, v in files.items() if v is not False}


def make_tree(**overrides) -> MappingTree:
    return MappingTree(f'tpl-{LABEL}', template_files(**overrides))


@pytest.fixture
def tree() -> MappingTree:
    return make_tree()


def with_description(**changes) -> MappingTree:
    return make_tree(**{'template_description.json': json.dumps(description(**changes))})


@pytest.fixture
def git(monkeypatch):
    """Run git in a repository, isolated from the user's and the system's configuration."""
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    for role in ('AUTHOR', 'COMMITTER'):
        monkeypatch.setenv(f'GIT_{role}_NAME', 'TemplateFlow tests')
        monkeypatch.setenv(f'GIT_{role}_EMAIL', 'tests@templateflow.invalid')

    def run(repo, *args: str) -> str:
        return run_git(repo, *args).decode()

    return run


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


def pinned(tmp_path_factory, url: str, name: str, md5: str | None = None) -> Path:
    """A file downloaded once (into ``$TFMGR_TEST_CACHE`` if set); skip when offline."""
    cache = Path(os.getenv('TFMGR_TEST_CACHE', tmp_path_factory.mktemp('pinned')))
    target = cache / name
    if not target.exists():
        try:
            urllib.request.urlretrieve(url, target)
        except OSError as exc:  # pragma: no cover
            pytest.skip(f'Cannot download {url}: {exc}')
    if md5 is not None and hashlib.md5(target.read_bytes()).hexdigest() != md5:
        target.unlink()
        pytest.fail(f'{name}: unexpected md5 (removed from the cache; run again)')
    return target


@pytest.fixture(scope='session')
def skeleton(tmp_path_factory) -> Path:
    """The legacy skeleton zip of the Archive before TemplateFlow 2.0 (old names)."""
    return pinned(
        tmp_path_factory,
        f'https://raw.githubusercontent.com/templateflow/python-client/{SKELETON_SHA}'
        '/templateflow/conf/templateflow-skel.zip',
        f'templateflow-skel-{SKELETON_SHA[:7]}.zip',
    )


@pytest.fixture(scope='session')
def skeleton_v2(tmp_path_factory) -> Path:
    """The v2 skeleton zip of the Archive before TemplateFlow 2.0 (manifest and renames)."""
    return pinned(
        tmp_path_factory,
        f'https://raw.githubusercontent.com/templateflow/python-client/{SKELETON_V2_SHA}'
        '/templateflow/conf/templateflow-skel-v2.zip',
        f'templateflow-skel-v2-{SKELETON_V2_SHA[:7]}.zip',
        SKELETON_V2_MD5,
    )
