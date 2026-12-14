"""``tfmgr add``: propose a new template to the TemplateFlow Archive.

The work happens in a work directory (by default, in the user's cache directory), and each
step is recorded in its ``state.json``, so that a run that fails resumes where it stopped:

1. ``copy``: the source folder is copied, byte for byte, into a DataLad dataset, with the
   template's metadata and LICENSE (``--fix``/``--fix-unsafe`` then apply
   ``tfmgr sanitize`` to the copies), and the generated files are written (atlas
   descriptions and the cohorts table, as ``tfmgr generate all`` does);
2. ``validate``: the TemplateFlow rules, strict and with image content: errors stop the
   run here, before anything is uploaded;
3. ``save``: ``datalad save``;
4. ``gin``: the data go to GIN, which the dataset records as its common data source;
5. ``github``: the dataset goes to the contributor's GitHub account;
6. ``pull-request``: ``tpl-<ID>.toml`` on a branch of the contributor's fork of the
   Archive, and a pull request to its intake branch.

When the source folder changes, the steps run again from ``copy``.
"""

from __future__ import annotations

import datetime
import filecmp
import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .io import run_command
from .tables import dump_json

STEPS = ('copy', 'validate', 'save', 'gin', 'github', 'pull-request')
UPSTREAM = 'templateflow/templateflow'
INTAKE_BRANCH = 'tpl-intake'
#: Where templateflow/intake-previews publishes the previews of proposed templates
PREVIEWS = 'https://www.templateflow.org/intake-previews'
#: Files of the dataset that the copy step writes (not copied from the source)
GENERATED = ('template_description.json', 'LICENSE', 'CHANGES')
#: Files of the dataset that are never deleted when mirroring the source
PROTECTED = ('.datalad', '.git', '.gitattributes', '.github', '.gitmodules')
ANNEX_KEY = re.compile(r'^MD5E-s(?P<size>[0-9]+)--(?P<md5>[0-9a-f]{32})')


class AddError(RuntimeError):
    """``tfmgr add`` cannot go on (the message says why and what to do)."""


def default_workdir(template_id: str) -> Path:
    from platformdirs import user_cache_dir

    return Path(user_cache_dir('tfmanager')) / f'tpl-{template_id}'


def _visible(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
        for name in sorted(filenames):
            if not name.startswith('.'):
                yield Path(dirpath, name).relative_to(root)


def fingerprint(source: Path) -> str:
    """Changes when a file of ``source`` is added, removed, or its content changes.

    Contents are hashed: sizes and modification times can stay the same after an edit
    (``cp -p``, ``touch -r``).
    """
    digest = hashlib.sha256()
    for rel in _visible(source):
        digest.update(f'{rel.as_posix()}\0{_md5(source / rel)}\n'.encode())
    return digest.hexdigest()


@dataclass
class State:
    """Progress of ``tfmgr add`` (``<workdir>/state.json``)."""

    path: Path
    data: dict = field(default_factory=dict)

    @classmethod
    def load(cls, workdir: Path) -> State:
        path = workdir / 'state.json'
        data = json.loads(path.read_text()) if path.exists() else {}
        return cls(path, data)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(dump_json(self.data))

    def done(self, step: str) -> bool:
        return step in self.data.get('done', [])

    def mark(self, step: str) -> None:
        self.data['done'] = [s for s in STEPS if s == step or self.done(s)]
        self.save()

    def reset_from(self, step: str) -> None:
        index = STEPS.index(step)
        self.data['done'] = [s for s in self.data.get('done', []) if STEPS.index(s) < index]
        self.save()


def _md5(path: Path) -> str:
    digest = hashlib.md5()  # noqa: S324 (git-annex MD5E keys)
    with path.open('rb') as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _same(src: Path, dest: Path) -> bool:
    """Whether ``dest`` (a file, or an annex link) already holds the content of ``src``."""
    if dest.is_symlink():
        match = ANNEX_KEY.match(Path(os.readlink(dest)).name)
        return bool(
            match and int(match['size']) == src.stat().st_size and match['md5'] == _md5(src)
        )
    return dest.is_file() and filecmp.cmp(src, dest, shallow=False)


def mirror(source: Path, dest: Path) -> list[str]:
    """Make ``dest`` hold the visible files of ``source``. Returns the paths that changed."""
    changed = []
    wanted = {rel for rel in _visible(source) if rel.as_posix() not in GENERATED}
    for rel in sorted(wanted):
        target = dest / rel
        if (target.exists() or target.is_symlink()) and _same(source / rel, target):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink()
        shutil.copy2(source / rel, target)
        changed.append(rel.as_posix())
    for rel in list(_visible(dest)):
        top = rel.parts[0]
        if rel in wanted or top in PROTECTED or rel.as_posix() in GENERATED:
            continue
        (dest / rel).unlink()
        changed.append(rel.as_posix())
    return changed


#: License texts tfmgr can write when the source has no LICENSE file
BUNDLED_LICENSES = {'CC0-1.0': 'CC0.LICENSE', 'CC-BY-4.0': 'CC-BY.LICENSE'}
DOI = re.compile(r'^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(?P<doi>10\.[0-9]{4,}/\S+)$', re.I)
#: Questions ``prepare_metadata`` asks: ``ask(key, question) -> answer``
Ask = Callable[[str, str], str]


def _pattern(name: str) -> re.Pattern:
    from .ruleset import load_ruleset

    return re.compile(load_ruleset().description_schema['$defs'][name]['pattern'])


def normalize_reference(ref: str) -> str:
    """DOIs as https://doi.org/ URLs (``doi:10.1/x`` and ``10.1/x`` included).

    >>> normalize_reference('doi:10.1101/2021.02.10.430678')
    'https://doi.org/10.1101/2021.02.10.430678'
    >>> normalize_reference('https://example.org/x')
    'https://example.org/x'
    """
    ref = ref.strip().strip('"')
    match = DOI.match(ref)
    return f'https://doi.org/{match["doi"]}' if match else ref


def _license_file(source: Path) -> Path | None:
    for name in ('LICENSE', 'LICENCE', 'COPYING', 'LICENSE.txt', 'LICENSE.md'):
        if (source / name).is_file():
            return source / name
    return None


def prepare_license(
    source: Path, declared: str | None, ask: Ask, answers: dict | None = None
) -> tuple[str, str]:
    """The SPDX expression of the template and the text of its LICENSE file."""
    from importlib.resources import files

    from . import licenses

    answers = {} if answers is None else answers
    path = _license_file(source)
    text = path.read_text() if path else None
    expression = licenses.header(text) or declared
    if not expression or not licenses.check(expression).valid:
        expression = _ask_until(
            ask,
            'License',
            'SPDX license identifier of the template (for example CC-BY-4.0 or CC0-1.0; '
            'LicenseRef-<Name> for other terms, with their text in LICENSE)',
            lambda text: licenses.check(text).valid,
            answers,
        )
    result = licenses.check(expression)
    if not result.valid:
        hint = '; '.join(f'{k}: did you mean {licenses.suggest(k)}?' for k in result.invalid)
        raise AddError(f'{expression!r} is not an SPDX license expression. {hint}'.strip())
    if result.software_only:
        raise AddError(
            f'{", ".join(result.software_only)}: GPL licenses are for software, and '
            'TemplateFlow does not accept them for data.'
        )
    expression = result.normalized
    header = f'SPDX-License-Identifier: {expression}'
    if text is not None:
        declared_header = licenses.header(text)
        if declared_header is None:
            return expression, f'{header}\n\n{text}'
        if not licenses.same(declared_header, expression):
            raise AddError(
                f'LICENSE says {declared_header!r}, but the template declares {expression!r}.'
            )
        return expression, text
    if expression not in BUNDLED_LICENSES:
        raise AddError(
            f'Write the text of {expression} in a LICENSE file of the template '
            '(tfmgr can only write CC0-1.0 and CC-BY-4.0 for you).'
        )
    bundled = (files('tfmanager') / 'data' / BUNDLED_LICENSES[expression]).read_text()
    return expression, f'{header}\n\n{bundled}'


def _ask_until(
    ask: Ask, key: str, question: str, valid: Callable[[str], bool], answers: dict
) -> str:
    """An answer (remembered in ``answers`` from earlier runs, or asked up to 3 times)."""
    if key in answers and valid(answers[key]):
        return answers[key]
    for _ in range(3):
        answer = ask(key, question).strip()
        if valid(answer):
            answers[key] = answer
            return answer
        question = f'{answer!r} is not valid. {question}'
    raise AddError(f'No valid {key} was given.')


def prepare_metadata(
    source: Path, template_id: str, ask: Ask, answers: dict | None = None
) -> tuple[dict, str]:
    """template_description.json and the LICENSE text, asking for what is missing.

    ``answers`` keeps the answers (a run that resumes does not ask again).
    """
    answers = {} if answers is None else answers
    from .ruleset import TEMPLATEFLOW_VERSION, load_ruleset

    if not (source / 'README.md').is_file():
        raise AddError(
            'README.md is missing: write a summary of how the template was built '
            '(subjects, acquisition, registration and averaging, references).'
        )
    path = source / 'template_description.json'
    metadata = json.loads(path.read_text()) if path.is_file() else {}
    if not isinstance(metadata, dict):
        raise AddError('template_description.json is not a JSON object.')
    metadata['Identifier'] = template_id

    if not str(metadata.get('Name', '')).strip():
        metadata['Name'] = _ask_until(
            ask, 'Name', 'A short description of the template (its "Name")', bool, answers
        )

    person = _pattern('person')
    authors = [a.strip() for a in metadata.get('Authors') or [] if str(a).strip()]
    if not authors or not all(person.match(a) for a in authors):
        answer = _ask_until(
            ask,
            'Authors',
            'Authors, as "Family I" (family name, then initials), separated by semicolons',
            lambda text: all(person.match(a.strip()) for a in text.split(';') if a.strip()),
            answers,
        )
        authors = [a.strip() for a in answer.split(';') if a.strip()]
    metadata['Authors'] = authors

    species = _pattern('species')
    if not isinstance(metadata.get('Species'), list) and not species.match(
        str(metadata.get('Species', ''))
    ):
        metadata['Species'] = _ask_until(
            ask,
            'Species',
            'Species, as its NCBI Taxonomy scientific name (for example Homo sapiens)',
            lambda text: bool(species.match(text)),
            answers,
        )

    refs = [normalize_reference(r) for r in metadata.get('ReferencesAndLinks') or [] if r]
    if not refs:
        answer = _ask_until(
            ask,
            'ReferencesAndLinks',
            'Publications (DOIs) and links describing the template, separated by spaces',
            bool,
            answers,
        )
        refs = [normalize_reference(r) for r in answer.split()]
    metadata['ReferencesAndLinks'] = refs

    rrid = str(metadata.get('RRID') or '').strip()
    if rrid and not rrid.startswith('RRID:'):
        rrid = f'RRID:{rrid}'
    if rrid:
        metadata['RRID'] = rrid

    expression, license_text = prepare_license(source, metadata.get('License'), ask, answers)
    metadata['License'] = expression
    metadata['BIDSVersion'] = load_ruleset().bids_version
    metadata['TemplateFlowVersion'] = TEMPLATEFLOW_VERSION
    return metadata, license_text


def pr_message(metadata: dict, template_id: str, gh_user: str, validation: str) -> str:
    cohorts = metadata.get('cohort') or {}
    return '\n'.join(
        [
            f'## {metadata.get("Name", "")}',
            '',
            f'Identifier: `{template_id}`',
            f'DataLad dataset: https://github.com/{gh_user}/tpl-{template_id}',
            '',
            '### Authors',
            ', '.join(metadata.get('Authors', [])) + '.',
            '',
            '### License',
            f'`{metadata.get("License", "")}`',
            '',
            '### Cohorts',
            f'{len(cohorts)} cohorts.' if cohorts else 'No cohorts.',
            '',
            '### References and links',
            '\n'.join(f'- {ref}' for ref in metadata.get('ReferencesAndLinks', [])) or 'N/A',
            '',
            '### Validation',
            validation,
            '',
            '### Preview',
            f'The preview of this template will be published at '
            f'{PREVIEWS}/templates/{template_id}/. Previews are built once a day, and go '
            'online after a TemplateFlow maintainer approves the upload: expect a day or two. '
            'A comment on this pull request will say when the preview is online.',
            '',
        ]
    )


@dataclass
class Add:
    """The steps of ``tfmgr add`` for one template."""

    template_id: str
    source: Path
    workdir: Path
    metadata: dict
    license_text: str
    gh_user: str
    gh_token: str
    nprocs: int = 1
    fix: str | None = None
    """``'safe'`` or ``'unsafe'``: apply ``tfmgr sanitize`` fixes to the copies."""
    echo: Callable[[str], None] = print

    @property
    def dataset(self) -> Path:
        return self.workdir / f'tpl-{self.template_id}'

    @property
    def branch(self) -> str:
        return f'pr/tpl-{self.template_id}'

    def run(self) -> State:
        state = State.load(self.workdir)
        source = fingerprint(self.source)
        inputs = {'source': source, 'metadata': self.metadata, 'fix': self.fix}
        if any(state.data.get(k) != v for k, v in inputs.items()):
            if state.data.get('done'):
                self.echo('The source or its metadata changed: starting again from the copy.')
            state.data.update(inputs)
            state.reset_from('copy')
        for step in STEPS:
            if state.done(step):
                self.echo(f'[{step}] done in a previous run.')
                continue
            self.echo(f'[{step}] ...')
            getattr(self, f'step_{step.replace("-", "_")}')(state)
            state.mark(step)
        return state

    # Steps ------------------------------------------------------------------------------

    def step_copy(self, state: State) -> None:
        from datalad import api as dl

        dataset = self.dataset
        if not (dataset / '.datalad').exists():
            dl.create(
                path=str(dataset),
                cfg_proc='text2git',
                initopts={'initial-branch': 'main'},
                description=self.metadata['Name'],
                on_failure='stop',
            )
            gitattributes = dataset / '.gitattributes'
            text = gitattributes.read_text().rstrip('\n')
            gitattributes.write_text(f'{text}\n*.gii annex.largefiles=anything\n')
        changed = mirror(self.source, dataset)
        self.echo(f'  {len(changed)} files copied or removed.')
        (dataset / 'template_description.json').write_text(dump_json(self.metadata))
        (dataset / 'LICENSE').write_text(self.license_text)
        if (self.source / 'CHANGES').exists():
            shutil.copy2(self.source / 'CHANGES', dataset / 'CHANGES')
        else:
            today = datetime.date.today().isoformat()
            (dataset / 'CHANGES').write_text(f'{today}: proposed with tfmgr add.\n')
        if self.fix:
            from .sanitize import fix

            fixed, updated = fix(dataset, unsafe=self.fix == 'unsafe')
            for path, codes in fixed.items():
                self.echo(f'  fixed {path}: {", ".join(codes)}')
            for line in updated:
                self.echo(f'  updated {line}')
        self.generate(dataset)

    def generate(self, dataset: Path) -> None:
        """Write the atlas descriptions and the cohorts table (``tfmgr generate all``)."""
        from .generate import GenerateError, pending, template_outputs, write_outputs
        from .tree import DirectoryTree

        try:
            outputs = template_outputs(DirectoryTree(dataset))
        except GenerateError as exc:
            raise AddError(str(exc)) from exc
        changes = pending(dataset, outputs)
        write_outputs(dataset, outputs, changes)
        for change in changes:
            self.echo(f'  {change.action}d {change.path}')

    def step_validate(self, state: State) -> None:
        from .tree import DirectoryTree
        from .validate import render, summary, validate_template

        issues = validate_template(
            DirectoryTree(self.dataset, trusted=True), mode='strict', level='content'
        )
        if any(i.code == 'TF700' for i in issues):
            raise AddError('The images could not be checked: install tfmanager[add].')
        meta = {'ruleset': _ruleset_version(), 'mode': 'strict', 'level': 'content'}
        state.data['validation'] = render(issues, 'markdown', meta)
        state.save()
        if summary(issues)['error']:
            raise AddError(
                render(issues, 'human', meta)
                + '\n\nFix these problems in the source folder and run `tfmgr add` again '
                '(`tfmgr sanitize --check` lists the image problems tfmgr can fix).'
            )
        self.echo(f'  {render(issues, "human", meta).splitlines()[-1]}')

    def step_save(self, state: State) -> None:
        from datalad import api as dl

        dl.save(
            dataset=str(self.dataset),
            message=f'add(tpl-{self.template_id}): contents proposed with tfmgr add',
            on_failure='stop',
        )

    def step_gin(self, state: State) -> None:
        # GIN stores the data (annexed files). Once it holds them, publishing it as the
        # dataset's common data source records it in the dataset, so anyone cloning the
        # GitHub repository (reviewers, the intake previews, the Archive's intake) gets
        # the data from GIN. Tokens are looked up by credential name (DATALAD_CREDENTIAL_
        # GIN_TOKEN), and an existing sibling is reconfigured, never replaced.
        from datalad import api as dl

        dataset = str(self.dataset)
        dl.create_sibling_gin(
            f'tpl-{self.template_id}',
            dataset=dataset,
            credential='gin',
            name='gin',
            access_protocol='https-ssh',
            existing='reconfigure',
            description=self.metadata['Name'],
            on_failure='stop',
        )
        dl.push(dataset=dataset, to='gin', jobs=self.nprocs, on_failure='stop')
        dl.siblings(
            action='configure',
            dataset=dataset,
            name='gin',
            as_common_datasrc='gin-src',
            on_failure='stop',
        )

    def step_github(self, state: State) -> None:
        from datalad import api as dl

        dataset = str(self.dataset)
        dl.create_sibling_github(
            reponame=f'tpl-{self.template_id}',
            dataset=dataset,
            name='github',
            credential='github',
            publish_depends='gin',
            existing='reconfigure',
            access_protocol='ssh',
            on_failure='stop',
        )
        dl.push(dataset=dataset, to='github', jobs=self.nprocs, on_failure='stop')

    def step_pull_request(self, state: State) -> None:
        env = {'GH_TOKEN': self.gh_token}
        found = run_command(
            [
                'gh', 'pr', 'list', '--repo', UPSTREAM, '--head', self.branch,
                '--state', 'open', '--json', 'url', '--jq', '.[0].url // ""',
            ],
            env=env,
        ).stdout.strip()  # fmt: skip
        if found:
            self.echo(f'  The pull request is open: {found}')
            state.data['pull_request'] = found
            return

        run_command(['gh', 'repo', 'fork', UPSTREAM, '--clone=false'], env=env)
        repo = self.workdir / 'templateflow'
        shutil.rmtree(repo, ignore_errors=True)
        run_command(
            [
                'git', 'clone', '--depth', '1', '--branch', INTAKE_BRANCH,
                f'https://github.com/{UPSTREAM}.git', str(repo),
            ]
        )  # fmt: skip
        run_command(['git', '-C', str(repo), 'checkout', '-b', self.branch])
        import toml

        intake = f'tpl-{self.template_id}.toml'
        (repo / intake).write_text(toml.dumps({'github': {'user': self.gh_user}}))
        run_command(['git', '-C', str(repo), 'add', intake])
        run_command(
            [
                'git', '-C', str(repo), 'commit', '-m',
                f'add(tpl-{self.template_id}): create intake file',
            ]
        )  # fmt: skip
        run_command(
            [
                'git', '-C', str(repo),
                '-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential',
                'push', '--force', f'https://github.com/{self.gh_user}/templateflow.git',
                f'HEAD:refs/heads/{self.branch}',
            ],
            env=env,
        )  # fmt: skip
        message = self.workdir / 'message.md'
        message.write_text(
            pr_message(
                self.metadata, self.template_id, self.gh_user, state.data.get('validation', '')
            )
        )
        url = run_command(
            [
                'gh', 'pr', 'create', '--repo', UPSTREAM, '--base', INTAKE_BRANCH,
                '--head', f'{self.gh_user}:{self.branch}',
                '--title', f'ADD: ``tpl-{self.template_id}``', '--body-file', str(message),
            ],
            env=env,
        ).stdout.strip()  # fmt: skip
        self.echo(f'  Pull request: {url}')
        self.echo(f'  Preview (within a day or two): {PREVIEWS}/templates/{self.template_id}/')
        state.data['pull_request'] = url


def _ruleset_version() -> str:
    from .ruleset import load_ruleset

    return load_ruleset().version
