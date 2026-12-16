"""CLI."""

import json
import os
from os import cpu_count, getcwd
from pathlib import Path

import click


def validate_name(ctx, param, value):
    """Check whether this template already exists in the Archive."""
    from templateflow.api import templates

    value = value[4:] if value.startswith('tpl-') else value
    if value in templates():
        raise click.BadParameter(f'A template with name {value} already exists in the Archive.')
    return value


@click.group()
@click.version_option(message='TF Archive manager %(version)s')
def cli():
    """The TemplateFlow Archive manager assists you in adding and updating templates."""
    pass


@cli.command()
@click.argument('template_id', callback=validate_name)
@click.option(
    '--gh-user',
    envvar='GITHUB_USER',
)
@click.password_option(
    '--gh-token',
    prompt='GitHub personal authentication token',
    confirmation_prompt=False,
    envvar='GITHUB_TOKEN',
)
@click.password_option(
    '--gin-token',
    prompt='GIN access token (https://gin.g-node.org/user/settings/applications)',
    confirmation_prompt=False,
    envvar='GIN_TOKEN',
)
@click.option('--path', type=click.Path(exists=True, file_okay=False))
@click.option('-j', '--nprocs', type=click.IntRange(min=1), default=cpu_count())
@click.option(
    '--workdir',
    type=click.Path(file_okay=False),
    help='Where the dataset is prepared, and progress recorded '
    "(default: tfmanager's cache directory). Run again to resume.",
)
@click.option(
    '--fix',
    'fix',
    flag_value='safe',
    default=None,
    help='Apply the safe fixes of `tfmgr sanitize` to the copied images.',
)
@click.option(
    '--fix-unsafe',
    'fix',
    flag_value='unsafe',
    help='Apply all the fixes of `tfmgr sanitize` (rescaling, rounding) to the copies.',
)
@click.option('--restart', is_flag=True, help='Forget earlier progress and start again.')
def add(template_id, gh_user, gh_token, gin_token, path, nprocs, workdir, fix, restart):
    """Add a new template.

    The template is copied into a DataLad dataset and checked against the TemplateFlow
    rules; its data are uploaded to GIN (https://gin.g-node.org), the dataset is
    published on GitHub, and a pull request proposes it to the TemplateFlow Archive.
    Each step is recorded, so a run that fails resumes where it stopped.
    """
    from .add import Add, AddError, State, default_workdir, prepare_metadata

    if not gh_user or not gh_token:
        raise click.BadParameter('Insufficient secrets to login into GitHub')
    if not gin_token:
        raise click.BadParameter('A GIN access token is needed to upload the data')

    source = Path(path or f'tpl-{template_id}').absolute()
    if not source.is_dir():
        raise click.UsageError(f'<{source}> does not exist.')
    workdir = Path(workdir).absolute() if workdir else default_workdir(template_id)
    state = State.load(workdir)
    if restart:
        state.data.pop('answers', None)
        state.reset_from('copy')
    answers = state.data.setdefault('answers', {})

    def ask(key, question):
        return click.prompt(question, type=str)

    os.environ['DATALAD_CREDENTIAL_GITHUB_TOKEN'] = gh_token
    os.environ['DATALAD_CREDENTIAL_GIN_TOKEN'] = gin_token
    try:
        metadata, license_text = prepare_metadata(source, template_id, ask, answers)
        state.save()
        click.echo(f'Work directory: {workdir}')
        state = Add(
            template_id=template_id,
            source=source,
            workdir=workdir,
            metadata=metadata,
            license_text=license_text,
            gh_user=gh_user,
            gh_token=gh_token,
            nprocs=nprocs,
            fix=fix,
            echo=click.echo,
        ).run()
    except AddError as exc:
        click.echo(str(exc), err=True)
        raise SystemExit(1) from exc
    finally:
        os.environ.pop('DATALAD_CREDENTIAL_GITHUB_TOKEN', None)
        os.environ.pop('DATALAD_CREDENTIAL_GIN_TOKEN', None)
    click.echo(f'Done: {state.data.get("pull_request", "")}')


@cli.command()
@click.argument('paths', nargs=-1, type=click.Path(exists=True))
@click.option(
    '--mode',
    type=click.Choice(('auto', 'strict', 'legacy')),
    default='auto',
    show_default=True,
    help='strict: TemplateFlow 2.0 rules; legacy: naming problems are warnings; '
    'auto: legacy for templates older than TemplateFlowVersion 2.0.0.',
)
@click.option(
    '--level',
    type=click.Choice(('names', 'metadata', 'content')),
    default='metadata',
    show_default=True,
    help='content opens images (needs their data and tfmanager[content]).',
)
@click.option(
    '--format',
    'fmt',
    type=click.Choice(('human', 'json', 'github', 'markdown')),
    default='human',
    show_default=True,
)
@click.option('--archive/--no-archive', default=None, help='Also check the Archive (TF8xx).')
@click.option('--show-info', is_flag=True, help='Also show informational issues.')
@click.option(
    '--trusted',
    is_flag=True,
    help='Follow git-annex links to open image data (do not use on untrusted clones).',
)
@click.option('-o', '--output', type=click.Path(dir_okay=False, writable=True))
@click.option(
    '--ref',
    help='Check the template as this commit (or branch, or tag) of --repo records it, '
    'without a checkout, instead of PATHS.',
)
@click.option(
    '--base',
    help='With --ref: also check the changes since this commit (TF9xx); --format json '
    'then writes the contribution report (contribution.json).',
)
@click.option(
    '--repo',
    type=click.Path(exists=True, file_okay=False),
    default='.',
    show_default=True,
    help='The template repository of --ref.',
)
@click.option(
    '--annex-ref',
    default='git-annex',
    show_default=True,
    help="With --base: the head's git-annex branch, whose remote.log names the GIN "
    'repositories that hold its content (TF906).',
)
@click.option(
    '--offline',
    is_flag=True,
    help='With --base: skip TF906, which asks GIN whether it serves the new content.',
)
@click.option(
    '--same-repo',
    is_flag=True,
    help="With --base: the head is a branch of the template's own repository (a "
    "maintainer's pull request), so TF904 is not checked.",
)
def validate(
    paths,
    mode,
    level,
    fmt,
    archive,
    show_info,
    trusted,
    output,
    ref,
    base,
    repo,
    annex_ref,
    offline,
    same_repo,
):
    """Validate templates against the TemplateFlow rule set.

    PATHS are template directories (tpl-<label>), Archive checkouts, or skeleton zips
    (default: the current directory). With --ref, the template is read from a commit of
    its repository; with --base too, the changes since the base are checked (TF9xx), as
    in a pull request. Exits with 1 if there are errors, 2 on usage errors.
    """
    from .contribution import ContributionError
    from .validate import NoTemplateError, render, summary, validate_path

    if base and not ref:
        raise click.UsageError('--base needs --ref.')
    if ref and (paths or archive):
        raise click.UsageError('--ref checks the template of --repo: give no PATHS or --archive.')
    issues, meta, document = [], {}, None
    try:
        if ref and base:
            from .annex import head
            from .contribution import check, diff, report

            result = check(
                diff(repo, base, ref),
                mode=mode,
                level=level,
                annex_ref=annex_ref,
                reach=None if offline else head,
                same_repo=same_repo,
            )
            issues, document = result.issues, report(result)
            meta = {k: document['validation'][k] for k in ('ruleset', 'mode', 'level')}
        elif ref:
            from .contribution import validate_ref

            issues, meta = validate_ref(repo, ref, mode=mode, level=level)
        else:
            for path in paths or (getcwd(),):
                found, meta = validate_path(
                    path, mode=mode, level=level, archive=archive, trusted=trusted
                )
                issues += found
    except (NoTemplateError, ContributionError) as exc:
        raise click.UsageError(str(exc)) from exc
    except Exception as exc:  # an internal error must not read as "errors found"
        click.echo(f'tfmgr validate failed: {exc!r}', err=True)
        raise SystemExit(2) from exc
    if document is not None and fmt == 'json':
        text = json.dumps(document, indent=2, ensure_ascii=False)
    else:
        text = render(issues, fmt=fmt, meta=meta, show_info=show_info)
    if output:
        Path(output).write_text(text + '\n')
    else:
        click.echo(text)
    raise SystemExit(1 if summary(issues)['error'] else 0)


@cli.command()
@click.argument('kind', type=click.Choice(('atlases', 'cohorts', 'templates', 'dataset', 'all')))
@click.argument('path', type=click.Path(exists=True, file_okay=False), default='.', required=False)
@click.option(
    '--check',
    is_flag=True,
    help='Change nothing: list the files to write, and exit with 1 if there are any.',
)
@click.option(
    '--ref',
    help='With --check, in a template: check this commit (or branch, or tag) of the '
    'repository at PATH, without a checkout.',
)
def generate(kind, path, check, ref):
    """Write the files generated from metadata.

    In a template (PATH is a tpl-<label> directory): `atlases` writes an atlas
    description for each row of tpl-<label>_atlases.tsv, `cohorts` writes the cohorts
    table from template_description.json, and `all` does both. At the root of the
    Archive: `templates` writes templates.tsv, `dataset` writes dataset_description.json,
    `all` does both, and `atlases` or `cohorts` apply to every template. Files no longer
    generated are deleted.

    Exits with 1 when --check finds files to write, and with 2 on errors.
    """
    from . import generate as gen
    from .tree import DirectoryTree
    from .validate.archive import template_dirs

    root = Path(path).resolve()
    if ref is not None:
        _generate_check_ref(kind, root, ref, check)
    try:
        if root.name.startswith('tpl-'):
            if kind in gen.ARCHIVE_KINDS:
                raise gen.GenerateError(f'{kind}: generated at the root of the Archive.')
            kinds = gen.TEMPLATE_KINDS if kind == 'all' else (kind,)
            jobs = [('', root, gen.template_outputs(DirectoryTree(root), kinds))]
        elif kind in gen.TEMPLATE_KINDS:
            jobs = [
                (f'{t.name}/', t, gen.template_outputs(DirectoryTree(t), (kind,)))
                for t in template_dirs(root)
            ]
        else:
            kinds = gen.ARCHIVE_KINDS if kind == 'all' else (kind,)
            jobs = [('', root, gen.archive_outputs(root, kinds))]
        found = 0
        for prefix, where, outputs in jobs:
            changes = gen.pending(where, outputs)
            found += len(changes)
            if not check:
                gen.write_outputs(where, outputs, changes)
            for change in changes:
                verb = f'would {change.action}' if check else f'{change.action}d'
                click.echo(f'{verb} {prefix}{change.path}')
    except (gen.GenerateError, OSError) as exc:
        click.echo(f'tfmgr generate failed: {exc}', err=True)
        raise SystemExit(2) from exc
    if not found:
        click.echo('Up to date.')
    raise SystemExit(1 if check and found else 0)


def _generate_check_ref(kind, root, ref, check):
    """``tfmgr generate --check --ref``: the generated files of a template's commit."""
    from . import generate as gen
    from .contribution import ContributionError, resolve, template_name
    from .io import CommandError
    from .tree import GitTree

    if not check:
        raise click.UsageError('--ref needs --check (a commit is not written to).')
    if kind in gen.ARCHIVE_KINDS:
        raise click.UsageError(f'{kind}: generated at the root of the Archive, not with --ref.')
    try:
        commit = resolve(root, ref)
        tree = GitTree(root, commit, name=template_name(root, commit))
        kinds = gen.TEMPLATE_KINDS if kind == 'all' else (kind,)
        changes = gen.pending_tree(tree, gen.template_outputs(tree, kinds))
    except ContributionError as exc:
        raise click.UsageError(str(exc)) from exc
    except (gen.GenerateError, CommandError) as exc:
        click.echo(f'tfmgr generate failed: {exc}', err=True)
        raise SystemExit(2) from exc
    for change in changes:
        click.echo(f'would {change.action} {change.path}')
    if not changes:
        click.echo('Up to date.')
    raise SystemExit(1 if changes else 0)


@cli.group()
def migrate():
    """Move the Archive's templates to TemplateFlow 2.0 (names and metadata)."""


@migrate.command()
@click.argument('archive', type=click.Path(exists=True, file_okay=False), default='.')
@click.option(
    '-t', '--template', 'templates', multiple=True, help='Only this template (tpl-<label>).'
)
@click.option(
    '--needs',
    is_flag=True,
    help='List the files whose facts are needed but whose data are absent, and stop.',
)
@click.option(
    '-o',
    '--output',
    type=click.Path(dir_okay=False, writable=True),
    help='Write the table to this file (default: the standard output).',
)
def headers(archive, templates, needs, output):
    """Read the facts of image headers that the migration needs, from an Archive checkout.

    The files are those whose names the migration cannot settle without their header:
    volumes without res (or in templates without res blocks), probabilistic segmentations
    without label, and GIFTI files without a suffix the rule set allows. Their data must be
    present (git-annex): fetch the files --needs lists, e.g. with `datalad get`.

    Exits with 1 when data are missing, and with 2 on errors (tfmanager[content] is needed
    to read headers).
    """
    from .migrate.headers import Header, dump, needed, read_header
    from .migrate.snapshot import load_checkout
    from .tree import DirectoryTree

    root = Path(archive)
    names = templates or sorted(
        p.name for p in root.iterdir() if p.name.startswith('tpl-') and (p / '.git').exists()
    )
    wanted, absent = [], []
    for name in names:
        snapshot = load_checkout(root / name)
        tree = DirectoryTree(root / name, trusted=True)
        for path in needed(snapshot):
            wanted.append((f'{name}/{path}', snapshot.entries[path].md5))
            if tree.local_path(path) is None:
                absent.append(f'{name}/{path}')
    if needs:
        for path in absent:
            click.echo(path)
        click.echo(f'{len(wanted)} files needed, {len(absent)} without data.', err=True)
        return
    if absent:
        click.echo(f'{len(absent)} files have no data, e.g. {absent[0]}.', err=True)
        click.echo('List them with --needs and fetch them (datalad get).', err=True)
        raise SystemExit(1)
    found = []
    try:
        for path, md5 in wanted:
            # The link's name, not the annex object's, tells nibabel the format
            found.append(Header(path=path, md5=md5, **read_header(root / path)))
    except (ImportError, ValueError, OSError) as exc:
        click.echo(f'tfmgr migrate headers failed: {exc}', err=True)
        raise SystemExit(2) from exc
    text = dump(found)
    if output:
        Path(output).write_text(text)
        click.echo(f'{len(found)} files read.', err=True)
    else:
        click.echo(text, nl=False)


@migrate.command()
@click.argument('archive', type=click.Path(exists=True, file_okay=False), default='.')
@click.option(
    '-t', '--template', 'templates', multiple=True, help='Only this template (tpl-<label>).'
)
@click.option(
    '--needs',
    is_flag=True,
    help='List the files whose facts are needed but whose data are absent, and stop.',
)
@click.option(
    '-o',
    '--output',
    type=click.Path(file_okay=False, writable=True),
    help='Write labels-2.0.0.tsv and labeltables-2.0.0.tsv into this directory.',
)
def labels(archive, templates, needs, output):
    """Read the label values of segmentations, from an Archive checkout.

    The files are the volumes and .label.gii files named dseg: the migration checks the
    lookup tables that apply to them against their values, and rebuilds the tables of
    surface atlases from the label tables of their GIFTI files. Their data must be present
    (git-annex): fetch the files --needs lists, e.g. with `datalad get`.

    Exits with 1 when data are missing, and with 2 on errors (tfmanager[content] is needed
    to read the data).
    """
    from .migrate.labels import BUNDLED, Labels, dump, needed, read_labels, table_id
    from .migrate.snapshot import load_checkout
    from .tree import DirectoryTree

    if not needs and not output:
        raise click.UsageError('Give -o DIR (or --needs).')
    root = Path(archive)
    names = templates or sorted(
        p.name for p in root.iterdir() if p.name.startswith('tpl-') and (p / '.git').exists()
    )
    wanted, absent = [], []
    for name in names:
        snapshot = load_checkout(root / name)
        tree = DirectoryTree(root / name, trusted=True)
        for path in needed(snapshot):
            wanted.append((f'{name}/{path}', snapshot.entries[path].md5))
            if tree.local_path(path) is None:
                absent.append(f'{name}/{path}')
    if needs:
        for path in absent:
            click.echo(path)
        click.echo(f'{len(wanted)} files needed, {len(absent)} without data.', err=True)
        return
    if absent:
        click.echo(f'{len(absent)} files have no data, e.g. {absent[0]}.', err=True)
        click.echo('List them with --needs and fetch them (datalad get).', err=True)
        raise SystemExit(1)
    found, tables = [], {}
    try:
        for path, md5 in wanted:
            facts, table = read_labels(root / path)
            tid = None
            if table is not None:
                tid = table_id(table)
                tables[tid] = table
            found.append(Labels(path=path, md5=md5, table=tid, **facts))
    except (ImportError, ValueError, OSError) as exc:
        click.echo(f'tfmgr migrate labels failed: {exc}', err=True)
        raise SystemExit(2) from exc
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    for name, text in zip(BUNDLED, dump(found, tables), strict=True):
        (out / name).write_text(text)
    click.echo(f'{len(found)} files read, {len(tables)} GIFTI label tables.', err=True)


@migrate.command('plan')
@click.option(
    '-t', '--template', 'templates', multiple=True, help='Plan this template (tpl-<label>).'
)
@click.option('--all', 'everything', is_flag=True, help='Plan every template of the source.')
@click.option(
    '--source',
    required=True,
    type=click.Path(exists=True),
    help='A v2 skeleton zip, a template checkout, or an Archive checkout.',
)
@click.option(
    '-o',
    '--output',
    required=True,
    type=click.Path(file_okay=False, writable=True),
    help='Write OUTPUT/tpl-<label>/{plan.json,plan.md,pr.md,renames.tsv} (and summary.md).',
)
@click.option('--date', help='Date of the CHANGES entry, YYYY-MM-DD (default: today).')
@click.option(
    '--config',
    'config_file',
    type=click.Path(exists=True, dir_okay=False),
    help='A config file instead of the one shipped with tfmanager.',
)
@click.option(
    '--authored',
    type=click.Path(exists=True, file_okay=False),
    help='Files written by hand, as AUTHORED/tpl-<label>/<path> (README.md, docs/...).',
)
@click.option(
    '--headers',
    'headers_file',
    type=click.Path(exists=True, dir_okay=False),
    help='Header facts read later (tfmgr migrate headers), added to those shipped.',
)
@click.option(
    '--labels',
    'labels_dir',
    type=click.Path(exists=True, file_okay=False),
    help='Label facts read later (tfmgr migrate labels -o DIR), added to those shipped.',
)
@click.option(
    '--legacy-skeleton',
    type=click.Path(exists=True, dir_okay=False),
    help="The legacy skeleton zip, for the exact names of M301's check.",
)
def plan(
    templates,
    everything,
    source,
    output,
    date,
    config_file,
    authored,
    headers_file,
    labels_dir,
    legacy_skeleton,
):
    """Plan the migration of templates to TemplateFlow 2.0 (nothing is changed).

    For each template, writes plan.json (what `tfmgr migrate apply` reads), plan.md (the
    complete plan, for review), pr.md (the body of its pull request) and renames.tsv (its
    rows); with --all, also summary.md.

    Exits with 0 when every plan is ready, with 1 when a plan is blocked (plan.md lists
    the findings that need a decision), and with 2 on errors.
    """
    import datetime
    import hashlib
    from importlib.resources import files

    from . import __version__
    from .migrate.config import ConfigError, load_config
    from .migrate.engine import plan_template
    from .migrate.headers import BUNDLED as HEADERS
    from .migrate.headers import HeaderIndex
    from .migrate.labels import BUNDLED as LABELS
    from .migrate.labels import LabelIndex
    from .migrate.legacy import load_legacy_zip
    from .migrate.report import document, summary_md, write_plan
    from .migrate.snapshot import load_source

    if bool(templates) == everything:
        raise click.UsageError('Give -t tpl-<label> (one or more) or --all.')

    def sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    data = files('tfmanager.migrate').joinpath('data')
    try:
        date = date or datetime.date.today().isoformat()
        datetime.date.fromisoformat(date)
        config = load_config(config_file)
        snapshots = load_source(source, None if everything else templates)
        headers = HeaderIndex.bundled()
        inputs = {
            'source': {'name': Path(source).name},
            'config': {'version': config.version, 'digest': config.digest},
            'headers': {'bundled': sha256(data.joinpath(HEADERS).read_bytes())},
            'labels': {'bundled': [sha256(data.joinpath(name).read_bytes()) for name in LABELS]},
        }
        if config_file:
            inputs['config']['file'] = Path(config_file).name
        if headers_file:
            extra = HeaderIndex.from_file(headers_file)
            headers = HeaderIndex({**headers.headers, **extra.headers})
            inputs['headers']['file'] = sha256(Path(headers_file).read_bytes())
        labels = LabelIndex.bundled()
        if labels_dir:
            extra = LabelIndex.from_files(*(Path(labels_dir) / name for name in LABELS))
            labels = LabelIndex(
                {**labels.labels, **extra.labels}, {**labels.tables, **extra.tables}
            )
            inputs['labels']['files'] = [
                sha256((Path(labels_dir) / name).read_bytes()) for name in LABELS
            ]
        legacy = None
        if legacy_skeleton:
            legacy = load_legacy_zip(legacy_skeleton)
            inputs['legacy_skeleton'] = {
                'name': Path(legacy_skeleton).name,
                'sha256': sha256(Path(legacy_skeleton).read_bytes()),
            }
    except (ConfigError, ValueError, OSError) as exc:
        click.echo(f'tfmgr migrate plan failed: {exc}', err=True)
        raise SystemExit(2) from exc

    out, docs = Path(output), {}
    for name, snapshot in snapshots.items():
        written = {}
        if authored and (Path(authored) / name).is_dir():
            root = Path(authored) / name
            written = {
                p.relative_to(root).as_posix(): p.read_bytes()
                for p in sorted(root.rglob('*'))
                if p.is_file()
            }
        try:
            result = plan_template(
                snapshot,
                config,
                headers,
                date=date,
                authored=written,
                labels=labels,
                legacy=None if legacy is None else legacy.get(name, set()),
            )
        except ValueError as exc:
            click.echo(f'{name}: planning failed: {exc}', err=True)
            raise SystemExit(2) from exc
        info = {
            **inputs,
            'source': {**inputs['source'], **snapshot.origin},
            'authored': {p: sha256(d) for p, d in written.items()},
        }
        doc = document(result, snapshot, config, version=__version__, date=date, inputs=info)
        write_plan(out / name, doc, snapshot)
        docs[name] = doc
        blocking = sum(f['blocking'] for f in doc['findings'])
        state = f'blocked ({blocking} findings)' if blocking else 'ready'
        click.echo(f'{name}: {state}', err=True)
    if everything:
        (out / 'summary.md').write_text(summary_md(docs))
    if any(d['status'] != 'ready' for d in docs.values()):
        raise SystemExit(1)


@migrate.command('apply')
@click.argument('plan_file', type=click.Path(exists=True, dir_okay=False))
@click.argument('checkout', type=click.Path(exists=True, file_okay=False))
@click.option('--branch', help="The branch to create (default: the plan's, migrate/2.0.0).")
@click.option('--dry-run', is_flag=True, help='Build and check the commits, and keep nothing.')
def apply_(plan_file, checkout, branch, dry_run):
    """Apply a plan to a checkout of its template: commits on a new branch.

    The first commit renames files (annexed files keep their keys), the second writes the
    metadata; a commit that would change nothing is left out. They are built and checked
    before any branch is created; the branch is then checked out. Nothing is pushed.

    Exits with 1 when the plan does not apply (nothing was changed), and with 2 on errors.
    """
    from .io import CommandError
    from .migrate.apply import LABELS, ApplyError, apply_plan, load_plan

    try:
        doc, digest = load_plan(plan_file)
        done = apply_plan(doc, checkout, plan_sha=digest, branch=branch, dry_run=dry_run)
    except ApplyError as exc:
        click.echo(f'tfmgr migrate apply: {exc}', err=True)
        raise SystemExit(1) from exc
    except (CommandError, OSError, ValueError) as exc:
        click.echo(f'tfmgr migrate apply failed: {exc}', err=True)
        raise SystemExit(2) from exc
    for check in done.checks:
        click.echo(f'ok: {check}')
    for part, commit in done.commits:
        click.echo(f'{LABELS[part]}: {commit}')
    if done.dry_run:
        click.echo('Dry run: nothing was kept, and the repository is unchanged.')
        return
    pr = Path(plan_file).with_name('pr.md')
    click.echo(
        f'{done.branch} is checked out. Next: push it (git push origin {done.branch}), '
        f'open the pull request with {pr} as its body, and replay its rows through the '
        'compatibility tests of the Python client.'
    )


@migrate.command('verify')
@click.argument('plan_file', type=click.Path(exists=True, dir_okay=False))
@click.argument('checkout', type=click.Path(exists=True, file_okay=False))
@click.option('--ref', default='HEAD', show_default=True, help='The commit to check.')
def verify(plan_file, checkout, ref):
    """Check that a commit (e.g. a rebased pull request) is the result of a plan.

    Exits with 1 when it is not (the differences are listed), and with 2 on errors.
    """
    from .io import CommandError
    from .migrate.apply import ApplyError, load_plan, verify_plan

    try:
        doc, _ = load_plan(plan_file)
        problems = verify_plan(doc, checkout, ref)
    except (ApplyError, CommandError, OSError, ValueError) as exc:
        click.echo(f'tfmgr migrate verify failed: {exc}', err=True)
        raise SystemExit(2) from exc
    for problem in problems:
        click.echo(problem, err=True)
    if problems:
        raise SystemExit(1)
    click.echo(f'{ref} is the result of the plan.')


@cli.command()
@click.argument(
    'template_dir', type=click.Path(exists=True, file_okay=False), default='.', required=False
)
@click.option(
    '--check',
    'action',
    flag_value='check',
    default=True,
    help='List the problems of the images (the default); change nothing.',
)
@click.option('--fix', 'action', flag_value='safe', help='Apply the safe fixes.')
@click.option(
    '--fix-unsafe',
    'action',
    flag_value='unsafe',
    help='Apply all fixes, including those that rescale or round values, or move images.',
)
@click.option(
    '--format', 'fmt', type=click.Choice(('human', 'json')), default='human', show_default=True
)
def sanitize(template_dir, action, fmt):
    """Check the images of a template (TF7xx rules), and fix what can be fixed.

    Like a linter: --check lists the problems, --fix applies the safe fixes (values and
    world coordinates are preserved), and --fix-unsafe also applies those that rescale or
    round values, or move the image in space. Exits with 1 if problems remain.
    """
    from . import sanitize as lint
    from .validate import render

    try:
        fixed, updated = ({}, [])
        if action != 'check':
            fixed, updated = lint.fix(template_dir, unsafe=action == 'unsafe')
        issues = lint.lint(template_dir)
    except ImportError as exc:
        click.echo(f'tfmgr sanitize needs tfmanager[content]: {exc}', err=True)
        raise SystemExit(2) from exc
    if fmt == 'json':
        click.echo(lint.as_json(issues, fixed, updated))
    else:
        for path, codes in fixed.items():
            click.echo(f'Fixed {path}: {", ".join(codes)}')
        for line in updated:
            click.echo(f'Updated template_description.json: {line}')
        if issues:
            click.echo(render(issues, 'human').rsplit('\n\n', 1)[0])
        click.echo(lint.summary(issues))
    raise SystemExit(1 if issues else 0)


@cli.command()
@click.argument('template_id')
@click.argument('field')
@click.option('--path', type=click.Path(exists=True))
def metadata(template_id, field, path):
    """Get a metadata entry from a template."""

    if template_id.startswith('tpl-'):
        template_id = template_id[4:]
    path = Path(path or f'tpl-{template_id}')
    metadata = json.loads((path / 'template_description.json').read_text())
    print(metadata.get(field))


if __name__ == '__main__':
    """ Install entry-point """
    cli()
