"""``tfmgr add``: propose a new template to the TemplateFlow Archive.

Before any work, the checks of ``tfmgr doctor`` run (``--skip-checks`` skips them). The
template is copied into a DataLad dataset, in a work directory (by default, in the user's
cache directory), and each step is recorded with the dataset, in its
``.git/tfmanager/state.json``, so that a run that fails resumes where it stopped:

1. ``copy``: the source folder is copied, byte for byte, into the dataset, with the
   template's metadata and LICENSE (``--fix``/``--fix-unsafe`` then apply
   ``tfmgr sanitize`` to the copies), and the generated files are written (atlas
   descriptions and the cohorts table, as ``tfmgr generate all`` does);
2. ``validate``: the TemplateFlow rules, strict and with image content: errors stop the
   run here, before anything is uploaded;
3. ``save``: ``datalad save``;
4. ``gin``: the data go to the contributor's repository on GIN (over SSH), which the
   dataset records as its common data source ``gin-<login>`` (``<login>`` is the GitHub
   login; ``gin-src`` is the name of TemplateFlow's GIN, once the template is in the
   Archive); then every annexed file must be served anonymously by GIN;
5. ``github``: the dataset goes to the contributor's GitHub account (over HTTPS, with the
   GitHub CLI's login);
6. ``pull-request``: ``tpl-<ID>.toml``, with the GitHub account and the commit to review,
   on a branch of the contributor's fork of the Archive (found by its parent, whatever its
   name), and a pull request to the Archive's intake branch. This step runs on every run:
   it updates the commit of the intake file and the block that tfmgr writes in the body of
   the open pull request (the rest of the body is left alone).

When the source folder changes, the steps run again from ``copy``. Answers to questions
are saved as soon as they are given. When the work directory is gone but the dataset is
on GitHub already, the dataset is cloned from GitHub and the run goes on. A dataset that
tfmanager 26.0 made, which named the contributor's GIN ``gin-src``, has it renamed to
``gin-<login>``.
"""

from __future__ import annotations

import datetime
import filecmp
import hashlib
import json
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import errors, forge
from . import gin as gin_mod
from .errors import UserError
from .io import CommandError, run_command, run_git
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
#: Pauses (seconds) before GIN is asked again for the files it does not serve yet
SERVE_WAIT = (3, 10, 30)
#: Where tfmgr keeps its records, in the dataset
STATE_DIR = Path('.git', 'tfmanager')
#: Identifiers of templates (``Identifier`` in template_description.json)
IDENTIFIER = re.compile(r'^[A-Za-z0-9]+$')


class AddError(UserError):
    """``tfmgr add`` cannot go on (the message says why and what to do)."""


def default_workdir(template_id: str) -> Path:
    from platformdirs import user_cache_dir

    return Path(user_cache_dir('tfmanager')) / f'tpl-{template_id}'


def check_identifier(value: str) -> str:
    """The identifier of a template, without ``tpl-``, if it follows the naming rules.

    >>> check_identifier('tpl-MNI152NLin2009cAsym')
    'MNI152NLin2009cAsym'
    >>> check_identifier('My_Template')  # doctest: +ELLIPSIS
    Traceback (most recent call last):
    ...
    tfmanager.errors.UsageError: 'My_Template' is not a template identifier: ...
    """
    value = value[4:] if value.startswith('tpl-') else value
    if not IDENTIFIER.match(value):
        raise errors.UsageError(
            f'{value!r} is not a template identifier: use letters and digits only '
            '(for example MNI152NLin2009cAsym).'
        )
    return value


def _visible(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
        for name in sorted(filenames):
            if not name.startswith('.'):
                yield Path(dirpath, name).relative_to(root)


def source_size(source: Path) -> int:
    return sum((source / rel).stat().st_size for rel in _visible(source))


def _md5(path: Path) -> str:
    digest = hashlib.md5()  # noqa: S324 (git-annex MD5E keys)
    with path.open('rb') as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


class Hashes:
    """MD5 checksums of files, kept between runs while their size and times are unchanged.

    A file is hashed again when its size, inode, modification time or change time differ:
    an edit that restores the modification time (``cp -p``, ``touch -r``) still changes the
    change time, which cannot be set. Files modified within ``RACY`` seconds of being hashed
    are not kept (the clock's resolution could hide a later edit).
    """

    RACY = 2.0

    def __init__(self, path: Path | None = None):
        self.path = path
        self.known: dict[str, list] = {}
        if path is not None and path.is_file():
            try:
                self.known = json.loads(path.read_text())
            except ValueError:
                self.known = {}
        self.hashed = 0
        """How many files were read (not found in the cache)."""
        self._used: set[str] = set()

    def md5(self, file: Path) -> str:
        st = file.stat()
        stamp = [st.st_size, st.st_ino, st.st_mtime_ns, st.st_ctime_ns]
        name = str(file.absolute())
        self._used.add(name)
        cached = self.known.get(name)
        if cached and cached[:4] == stamp:
            return cached[4]
        digest = _md5(file)
        self.hashed += 1
        if time.time() - max(st.st_mtime, st.st_ctime) > self.RACY:
            self.known[name] = [*stamp, digest]
        return digest

    def save(self) -> None:
        """Keep the checksums of the files asked about (all of them, if none was)."""
        if self.path is not None:
            used = {k: v for k, v in self.known.items() if k in self._used}
            _write(self.path, json.dumps(used if self._used else self.known))


def _write(path: Path, text: str) -> None:
    """Write a file whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.tmp')
    tmp.write_text(text)
    os.replace(tmp, path)


def fingerprint(source: Path, hashes: Hashes | None = None) -> str:
    """Changes when a file of ``source`` is added, removed, or its content changes."""
    hashes = hashes or Hashes()
    digest = hashlib.sha256()
    for rel in _visible(source):
        digest.update(f'{rel.as_posix()}\0{hashes.md5(source / rel)}\n'.encode())
    return digest.hexdigest()


class Answers(dict):
    """Answers to questions, saved as soon as each is given."""

    def __init__(self, data: dict, save: Callable[[], None]):
        super().__init__(data)
        self._save = save

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self._save()


@dataclass
class State:
    """Progress of ``tfmgr add``, kept with the dataset (``.git/tfmanager/state.json``)."""

    path: Path
    data: dict = field(default_factory=dict)

    @classmethod
    def load(cls, dataset: Path) -> State:
        return cls.from_file(dataset / STATE_DIR / 'state.json')

    @classmethod
    def from_file(cls, path: Path) -> State:
        data = json.loads(path.read_text()) if path.exists() else {}
        return cls(path, data)

    def save(self) -> None:
        _write(self.path, dump_json(self.data))

    def answers(self) -> Answers:
        """The saved answers; setting one saves the state."""

        def save() -> None:
            self.data['answers'] = dict(answers)
            self.save()

        answers = Answers(self.data.get('answers', {}), save)
        return answers

    def done(self, step: str) -> bool:
        return step in self.data.get('done', [])

    def mark(self, step: str) -> None:
        self.data['done'] = [s for s in STEPS if s == step or self.done(s)]
        self.save()

    def reset_from(self, step: str) -> None:
        index = STEPS.index(step)
        self.data['done'] = [s for s in self.data.get('done', []) if STEPS.index(s) < index]
        self.save()


def _same(src: Path, dest: Path, hashes: Hashes) -> bool:
    """Whether ``dest`` (a file, or an annex link with its content) holds ``src``'s content.

    An annex link whose content is absent (a clone) does not count: the file is copied
    again, so that it can be validated, and ``datalad save`` annexes it under the same key.
    """
    if dest.is_symlink():
        match = ANNEX_KEY.match(Path(os.readlink(dest)).name)
        return bool(
            match
            and dest.exists()
            and int(match['size']) == src.stat().st_size
            and match['md5'] == hashes.md5(src)
        )
    return dest.is_file() and filecmp.cmp(src, dest, shallow=False)


def mirror(source: Path, dest: Path, hashes: Hashes | None = None) -> list[str]:
    """Make ``dest`` hold the visible files of ``source``. Returns the paths that changed."""
    hashes = hashes or Hashes()
    changed = []
    wanted = {rel for rel in _visible(source) if rel.as_posix() not in GENERATED}
    for rel in sorted(wanted):
        target = dest / rel
        if (target.exists() or target.is_symlink()) and _same(source / rel, target, hashes):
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


def pr_message(
    metadata: dict, template_id: str, gh_user: str, validation: str, commit: str = ''
) -> str:
    cohorts = metadata.get('cohort') or {}
    dataset = f'https://github.com/{gh_user}/tpl-{template_id}'
    return '\n'.join(
        [
            f'## {metadata.get("Name", "")}',
            '',
            f'Identifier: `{template_id}`',
            f'DataLad dataset: {dataset}',
            *([f'Commit to review: [`{commit[:12]}`]({dataset}/tree/{commit})'] if commit else []),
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


def written_by_26_0(body: str, template_id: str, gh_user: str) -> bool:
    r"""Whether a pull request's description still starts as tfmanager 26.0 wrote it.

    tfmanager 26.0 wrote no markers; its description opened with the template's name, its
    identifier and its dataset:

    >>> body = (
    ...     '## A template\n\nIdentifier: `X`\n'
    ...     'DataLad dataset: https://github.com/jane/tpl-X\n\n### Authors\n'
    ... )
    >>> written_by_26_0(body, 'X', 'jane')
    True
    >>> written_by_26_0(f'Thanks for this template!\n\n{body}', 'X', 'jane')
    False
    """
    opening = re.compile(
        rf'## [^\n]*\n\nIdentifier: `{re.escape(template_id)}`\n'
        rf'DataLad dataset: https://github\.com/(?i:{re.escape(gh_user)})/'
        rf'tpl-{re.escape(template_id)}\n'
    )
    text = body.replace('\r\n', '\n')
    return forge.BEGIN not in text and opening.match(text) is not None


def preflight(
    workdir: Path,
    need_bytes: int,
    gin_token: str | None,
    gh_env: dict | None,
    echo: Callable[..., None] = print,
) -> str:
    """Run the checks of ``tfmgr doctor``; the GitHub login, or an error with their code."""
    from .doctor import Doctor, exit_code, render

    findings = Doctor(
        workdir=workdir, gin_token=gin_token, need_bytes=need_bytes, gh_env=gh_env
    ).checks()
    code = exit_code(findings)
    if code:
        echo(render(findings))
        exc = errors.EnvironmentProblem(
            'tfmgr add cannot start: fix the errors above (`tfmgr doctor` checks again).'
        )
        exc.exit_code = code
        raise exc
    for finding in findings:
        if finding.status == 'warning':
            echo(f'Warning: {finding.message}')
            if finding.fix:
                echo(f'  To fix it: {finding.fix}')
    return next(f for f in findings if f.check == 'github').details['login']


@dataclass
class Add:
    """The steps of ``tfmgr add`` for one template."""

    template_id: str
    source: Path
    workdir: Path
    gh_user: str
    """The GitHub login of the contributor (``gh``'s)."""
    metadata: dict = field(default_factory=dict)
    license_text: str = ''
    nprocs: int = 1
    fix: str | None = None
    """``'safe'`` or ``'unsafe'``: apply ``tfmgr sanitize`` fixes to the copies."""
    echo: Callable[[str], None] = print
    github: forge.GitHub = field(default_factory=forge.GitHub)
    gin: gin_mod.Gin = field(default_factory=gin_mod.Gin)
    head: Callable | None = None
    """How GIN is asked for a key (default: :func:`tfmanager.annex.head`)."""
    sleep: Callable[[float], None] = time.sleep

    def __post_init__(self):
        self.hashes = Hashes()

    @property
    def name(self) -> str:
        return f'tpl-{self.template_id}'

    @property
    def dataset(self) -> Path:
        return self.workdir / self.name

    @property
    def branch(self) -> str:
        return f'pr/{self.name}'

    # The dataset and its state ----------------------------------------------------------

    def prepare(self, restart: bool = False) -> State:
        """Find the dataset and its state; clone it from GitHub, or create it, if absent."""
        dataset = self.dataset
        legacy = State.from_file(self.workdir / 'state.json')  # tfmanager 26.0
        fresh = not (dataset / '.git').is_dir()
        if fresh:
            published = f'{self.gh_user}/{self.name}'
            found = self.github.repo(published)
            if found is not None and found.get('fork'):
                raise AddError(
                    f'{forge.GITHUB}/{published} is a fork of another repository, and tfmgr '
                    f'add needs that name for the dataset of {self.name}.',
                    'Rename or delete that fork on GitHub, then run tfmgr add again.',
                )
            if found is not None:
                self.echo(
                    f'No dataset in {dataset}, but an earlier run published it at '
                    f'{forge.GITHUB}/{published}: cloning it, to go on from there. If an '
                    'earlier run had another work directory, run tfmgr add with that '
                    '--workdir to go on from its records. Without --workdir, tfmgr add works '
                    'in your cache directory, which the system may clear: give the same '
                    '--workdir on every run to keep the work elsewhere.'
                )
                self._clone(forge.repo_url(published))
            else:
                self._warn_if_in_archive()
                self._create()
        state = State.load(dataset)
        if legacy.data:
            self._adopt(state, legacy, fresh)
        recorded = self.recorded_gin()
        if recorded and recorded[0] == gin_mod.TEMPLATEFLOW_SOURCE:
            self._rename_source(recorded[0])
            state.reset_from('gin')  # GIN and GitHub get the new name
        if recorded and not (state.data.get('gin') or {}).get('url'):
            state.data['gin'] = {'url': recorded[1]}
        if restart:
            state.data.pop('answers', None)
            state.data.pop('done', None)
        state.save()
        return state

    def _adopt(self, state: State, legacy: State, fresh: bool) -> None:
        """Take over the state that tfmanager 26.0 kept in the work directory."""
        kept = dict(legacy.data)
        if fresh:  # its dataset is gone: only the answers and the accounts still hold
            kept = {k: v for k, v in kept.items() if k in ('answers', 'pull_request')}
        state.data = {**kept, **state.data}
        legacy.path.unlink()
        self.echo(
            f'An earlier version of tfmgr kept the progress of {self.name} in {legacy.path}; '
            f'it is now kept with the dataset, in {state.path}.'
        )

    def _warn_if_in_archive(self) -> None:
        """Warn (only) when the Archive has a template of this name already."""
        try:
            found = self.github.repo(f'templateflow/{self.name}')
        except (CommandError, errors.TfmgrError, OSError, ValueError):
            return  # the check is optional
        if found is not None:
            self.echo(
                f'Warning: the Archive has a template named {self.template_id} already '
                f'({forge.GITHUB}/templateflow/{self.name}). New templates need a new name; '
                'changes to that template are proposed by pull request to its repository.'
            )

    def _create(self) -> None:
        from datalad import api as dl

        dl.create(
            path=str(self.dataset),
            cfg_proc='text2git',
            initopts={'initial-branch': 'main'},
            description=f'{self.name}, proposed with tfmgr add',
            on_failure='stop',
        )
        gitattributes = self.dataset / '.gitattributes'
        text = gitattributes.read_text().rstrip('\n')
        gitattributes.write_text(f'{text}\n*.gii annex.largefiles=anything\n')

    def _clone(self, url: str) -> None:
        from datalad import api as dl

        self.workdir.mkdir(parents=True, exist_ok=True)
        dl.clone(source=url, path=str(self.dataset), on_failure='stop')
        recorded = self.recorded_gin()
        if recorded:
            self._verify_source(recorded[0])

    def _verify_source(self, name: str) -> None:
        """Accept the GIN source that the clone records, as git-annex asks before a push.

        Recent git-annex refuses to push a clone's git-annex branch until its special
        remotes are verified (``git annex verifyremote``): this one is the contributor's
        own GIN repository for this template.
        """
        cmd = ['git', '-C', str(self.dataset), 'annex', 'verifyremote', name]
        proc = run_command(cmd, check=False)
        safe = re.search(r'--safe (\S+)', f'{proc.stdout}\n{proc.stderr}')
        if safe:  # older git-annex has no verifyremote, and needs none
            run_command([*cmd, '--safe', safe[1]])

    def _rename_source(self, old: str) -> None:
        """Give the contributor's GIN, recorded as ``old``, its name ``gin-<login>``."""
        new = gin_mod.source_name(self.gh_user)
        run_command(['git', '-C', str(self.dataset), 'annex', 'renameremote', old, new])
        config = ['git', '-C', str(self.dataset), 'config', '--get', f'remote.{old}.url']
        if run_command(config, check=False).returncode == 0:  # the remote git-annex enabled
            self._git('remote', 'rename', old, new)
        self.echo(
            f"The dataset named its GIN repository {old}, the name of TemplateFlow's GIN "
            f'once the template is in the Archive: it is now {new}.'
        )

    def recorded_gin(self) -> tuple[str, str] | None:
        """``(name, url)`` of the contributor's GIN, as the dataset records it."""
        try:
            text = run_git(self.dataset, 'show', 'git-annex:remote.log').decode()
        except CommandError:
            return None
        return gin_mod.contributor_source(gin_mod.sources(text), self.gh_user, self.name)

    def _git(self, *args: str) -> str:
        return run_git(self.dataset, *args).decode().strip()

    def _set_remote(self, name: str, url: str, push: str | None = None) -> None:
        config = ['git', '-C', str(self.dataset), 'config']
        missing = run_command([*config, '--get', f'remote.{name}.url'], check=False).returncode
        self._git('remote', 'add' if missing else 'set-url', name, url)
        for key in ('pushurl', 'annexurl'):
            if push:
                # git-annex talks to a remote by its URL; annexurl is where it uploads
                self._git('config', f'remote.{name}.{key}', push)
            else:  # e.g. an SSH address that tfmanager 26.0 set
                run_command([*config, '--unset-all', f'remote.{name}.{key}'], check=False)

    def annexed_keys(self) -> list[str]:
        """The annex keys of the files of the dataset's HEAD."""
        from .tree import GitTree

        tree, keys = GitTree(self.dataset, 'HEAD'), []
        for path in tree.files():
            target = tree.link_target(path)
            if target is None and tree.is_annexed(path):
                target = (tree.read_bytes(path) or b'').decode().strip()
            if target:
                keys.append(target.rsplit('/', 1)[-1])
        return sorted(set(keys))

    # Steps ------------------------------------------------------------------------------

    def run(self, state: State | None = None) -> State:
        state = state or self.prepare()
        self.hashes = Hashes(self.dataset / STATE_DIR / 'hashes.json')
        source = fingerprint(self.source, self.hashes)
        self.hashes.save()
        inputs = {'source': source, 'metadata': self.metadata, 'fix': self.fix}
        if any(state.data.get(k) != v for k, v in inputs.items()):
            if state.data.get('done'):
                self.echo('The source or its metadata changed: starting again from the copy.')
            state.data.update(inputs)
            state.reset_from('copy')
        if state.done('github') and not (state.data.get('github') or {}).get('commit'):
            state.reset_from('github')  # tfmanager 26.0 did not record the pushed commit
        for step in STEPS:
            if state.done(step) and step != 'pull-request':
                self.echo(f'[{step}] done in a previous run.')
                continue
            self.echo(f'[{step}] ...')
            try:
                getattr(self, f'step_{step.replace("-", "_")}')(state)
            except errors.TfmgrError:
                raise
            except Exception as exc:
                known = errors.from_exception(exc, f'{step} step')
                if known is None:
                    raise
                raise known from exc
            finally:
                self.hashes.save()
            state.mark(step)
        return state

    def step_copy(self, state: State) -> None:
        dataset = self.dataset
        changed = mirror(self.source, dataset, self.hashes)
        self.echo(f'  {len(changed)} files copied or removed.')
        (dataset / 'template_description.json').write_text(dump_json(self.metadata))
        (dataset / 'LICENSE').write_text(self.license_text)
        if (self.source / 'CHANGES').exists():
            shutil.copy2(self.source / 'CHANGES', dataset / 'CHANGES')
        elif not (dataset / 'CHANGES').exists():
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
            raise errors.EnvironmentProblem(
                'The images could not be checked.', 'pip install "tfmanager[add]"'
            )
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
            message=f'add({self.name}): contents proposed with tfmgr add',
            on_failure='stop',
        )

    def step_gin(self, state: State) -> None:
        # GIN stores the data (annexed files), uploaded over SSH. Once it holds them,
        # publishing it as the dataset's common data source records it in the dataset, so
        # anyone cloning the GitHub repository (reviewers, the intake previews, the
        # Archive's intake) gets the data from GIN, anonymously over HTTPS.
        from datalad import api as dl

        url = (state.data.get('gin') or {}).get('url')
        if not url:
            user = self.gin.user()
            url = gin_mod.https_url(user, self.name)
            if not self.gin.exists(user, self.name):
                self.gin.create(self.name, self.metadata.get('Name', ''))
                self.echo(f'  created {url}')
            state.data['gin'] = {'url': url}
            state.save()
        self._set_remote('gin', url, push=gin_mod.ssh_url(*gin_mod.split_url(url)))
        try:
            dl.push(dataset=str(self.dataset), to='gin', jobs=self.nprocs, on_failure='stop')
        except Exception as exc:
            if re.search(r'non-fast-forward|\[rejected\]|fetch first', str(exc)):
                raise AddError(
                    f'{url} has commits that this dataset does not have.',
                    'The GIN repository was not made from this dataset (an earlier run whose '
                    'work directory is gone?). Delete it on GIN (Settings, Danger Zone) and '
                    'run tfmgr add again, or run it with the --workdir of that earlier run.',
                ) from exc
            raise
        if self.recorded_gin() is None:
            dl.siblings(
                action='configure',
                dataset=str(self.dataset),
                name='gin',
                as_common_datasrc=gin_mod.source_name(self.gh_user),
                on_failure='stop',
            )
        self.check_served(url)

    def check_served(self, url: str) -> None:
        """Every annexed file must be downloadable from GIN without an account."""
        keys = self.annexed_keys()
        missing = gin_mod.unserved(url, keys, self.head)
        for pause in SERVE_WAIT:  # GIN may take a moment to serve what it just received
            if not missing:
                break
            self.echo(
                f'  GIN does not serve {len(missing)} of the {len(keys)} annexed files yet; '
                'asking again.'
            )
            self.sleep(pause)
            missing = gin_mod.unserved(url, missing, self.head)
        if missing and all(gin_mod.unreachable(r) for r in missing.values()):
            reason = next(iter(missing.values()))
            raise errors.RemoteError(f'GIN could not be asked for the data: {reason}')
        if missing:
            key, reason = next(iter(missing.items()))
            raise AddError(
                f'GIN does not serve {len(missing)} of the {len(keys)} annexed files of the '
                f'dataset (for example {key}: {reason}).',
                f'Check that {url} is public, then run tfmgr add again: it uploads what is '
                'missing.',
            )
        self.echo(f'  GIN serves the {len(keys)} annexed files.')

    def step_github(self, state: State) -> None:
        full_name = f'{self.gh_user}/{self.name}'
        if self.github.repo(full_name) is None:
            self.github.create_repo(self.name, self.metadata.get('Name', ''))
            self.echo(f'  created {forge.GITHUB}/{full_name}')
        self._set_remote('github', forge.repo_url(full_name))
        branch = self._git('symbolic-ref', '--short', 'HEAD')
        refs = [f'HEAD:refs/heads/{branch}']
        if self._git('branch', '--list', 'git-annex'):
            refs.append('refs/heads/git-annex:refs/heads/git-annex')
        self.github.push(self.dataset, 'github', refs)
        state.data['github'] = {'user': self.gh_user, 'commit': self._git('rev-parse', 'HEAD')}

    def step_pull_request(self, state: State) -> None:
        commit = (state.data.get('github') or {}).get('commit')
        pulls = self.github.pulls(UPSTREAM, self.gh_user, self.branch)
        pull = pulls[0] if pulls and pulls[0]['state'] == 'open' else None
        merged = [p for p in pulls if p.get('merged_at')]
        if pull is None and merged:
            state.data['pull_request'] = merged[0]['html_url']
            self.echo(f'  {merged[0]["html_url"]} was merged: nothing left to do.')
            return
        if pull is not None:  # the fork the pull request comes from
            fork = pull['head']['repo']['full_name']
        else:
            fork = self.github.fork(UPSTREAM, self.gh_user)
        if self._intake(fork, commit):
            self.echo(f'  {self.name}.toml: commit {commit[:12]}, on {fork} ({self.branch})')
        body = forge.block(
            pr_message(
                self.metadata,
                self.template_id,
                self.gh_user,
                state.data.get('validation', ''),
                commit,
            )
        )
        if pull is not None:
            old_body = pull.get('body') or ''
            if written_by_26_0(old_body, self.template_id, self.gh_user):
                new_body = body  # as tfmanager 26.0 wrote it: tfmgr's block replaces it
            else:  # tfmgr's block is replaced, or appended; the rest is left alone
                new_body = forge.set_block(old_body, body)
            if new_body != old_body:
                self.github.update_body(UPSTREAM, pull['number'], new_body)
                self.echo('  The description of the pull request is updated.')
            url = pull['html_url']
            self.echo(f'  The pull request is open: {url}')
        else:
            url = self.github.create_pull(
                UPSTREAM,
                f'ADD: ``{self.name}``',
                f'{self.gh_user}:{self.branch}',
                INTAKE_BRANCH,
                body,
            )['html_url']
            self.echo(f'  Pull request: {url}')
            self.echo(f'  Preview (within a day or two): {PREVIEWS}/templates/{self.template_id}/')
        state.data['pull_request'] = url

    def _intake(self, fork: str, commit: str) -> bool:
        """Write the intake file on the pull request's branch of the fork; ``True`` if pushed."""
        import toml

        repo = self.workdir / 'templateflow'
        shutil.rmtree(repo, ignore_errors=True)
        repo.mkdir(parents=True)

        def git(*args: str, check: bool = True):
            return self.github.git(repo, *args, check=check)

        git('init', '-q')
        fork_url = forge.repo_url(fork)
        listed = git('ls-remote', '--exit-code', '--heads', fork_url, self.branch, check=False)
        if listed.returncode not in (0, 2):
            raise CommandError(f'`git ls-remote {fork_url}` failed: {listed.stderr.strip()}')
        exists = listed.returncode == 0
        if exists:
            git('fetch', '-q', '--depth', '1', fork_url, f'refs/heads/{self.branch}')
        else:
            upstream = forge.repo_url(UPSTREAM)
            git('fetch', '-q', '--depth', '1', upstream, f'refs/heads/{INTAKE_BRANCH}')
        git('checkout', '-q', '-B', 'intake', 'FETCH_HEAD')
        intake = repo / f'{self.name}.toml'
        text = toml.dumps({'github': {'user': self.gh_user, 'commit': commit}})
        if exists and intake.is_file() and intake.read_text() == text:
            return False
        intake.write_text(text)
        git('add', intake.name)
        what = f'review commit {commit[:12]}' if exists else 'create intake file'
        git('commit', '-q', '-m', f'add({self.name}): {what}')
        self.github.push(repo, fork_url, [f'HEAD:refs/heads/{self.branch}'])
        return True


def _ruleset_version() -> str:
    from .ruleset import load_ruleset

    return load_ruleset().version
