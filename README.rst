The TemplateFlow Archive manager
================================
This tool eases the processes of adding new templates and updating
existing one in the `TemplateFlow Archive <https://github.com/templateflow/templateflow>`__.

Validating a template
---------------------
``tfmgr validate`` checks templates against the TemplateFlow rule set
(``tfmanager/schema/``)::

    pip install tfmanager
    tfmgr validate tpl-MyTemplate          # a template directory
    tfmgr validate path/to/templateflow    # every template of an Archive checkout
    tfmgr validate --format json -o report.json tpl-MyTemplate

Templates older than TemplateFlowVersion 2.0.0 are checked in legacy mode, where naming
problems are warnings (``--mode strict`` or ``--mode legacy`` override it). Image headers
and values are only checked with ``--level content``, which needs ``tfmanager[content]``
and the images' data. The command exits with 1 when there are errors, and 2 when it
could not run.

Generating files
----------------
Some files are generated from the metadata, and ``tfmgr validate`` reports them when they
are missing or out of date. ``tfmgr generate`` writes them::

    tfmgr generate all tpl-MyTemplate               # atlas descriptions and cohorts table
    tfmgr generate all path/to/templateflow         # templates.tsv and dataset_description.json
    tfmgr generate all tpl-MyTemplate --check       # list what would change; change nothing

In a template, ``atlases`` writes an ``atlas-<label>_description.json`` for each row of
``tpl-<label>_atlases.tsv``, and ``cohorts`` writes ``tpl-<label>_cohorts.tsv`` (and its
sidecar) from the ``cohort`` block of template_description.json. At the root of the
Archive, ``templates`` writes templates.tsv and ``dataset`` writes dataset_description.json,
whose ``TemplateFlowVersion`` becomes 2.0.0 once every template is at 2.0.0. Files no
longer generated are deleted. With ``--check``, the command exits with 1 when there are
files to write.

Checking and fixing images
--------------------------
``tfmgr sanitize`` works like a linter on the images of a template (rules TF701 to
TF711; needs ``tfmanager[content]``)::

    tfmgr sanitize tpl-MyTemplate               # --check (the default): list the problems
    tfmgr sanitize --fix tpl-MyTemplate         # apply the safe fixes
    tfmgr sanitize --fix-unsafe tpl-MyTemplate  # apply all of them

Safe fixes keep the values and the world coordinates of every voxel: reorienting to RAS,
setting unset units to mm, storing labels as the smallest unsigned integer type, and
integer-valued images as int16. Unsafe fixes change values or move the image: rescaling
probabilities into [0, 1], removing the rotation of oblique images, setting the qform to
the sform when they disagree, and storing floating-point images as int16 with a slope and
an intercept. When a fix moves the grid of every image of a resolution, the ``res`` block
of template_description.json is updated to match. Annexed images are replaced by regular
files (``datalad save`` annexes them again).

Adding a template
-----------------
Adding a template needs DataLad and git-annex, and the GitHub CLI (``gh``) logged in to
GitHub (``gh auth login``): ``pip install tfmanager[add]``. First check that everything is
ready::

    tfmgr doctor

``tfmgr doctor`` checks git and git-annex, the GitHub CLI and its login (``gh auth
login``), your git identity, SSH access to GIN (the data are uploaded over SSH), the GIN
token if one is given (``GIN_TOKEN``), and the free disk space. It changes nothing. Then::

    tfmgr add MyTemplate --path tpl-MyTemplate

``tfmgr add`` runs the checks of ``tfmgr doctor`` first (``--skip-checks`` skips them),
asks for the metadata that template_description.json misses (with an SPDX license
identifier), copies the template into a DataLad dataset without changing it (``--fix`` and
``--fix-unsafe`` apply ``tfmgr sanitize`` fixes to the copies), writes the generated files
(as ``tfmgr generate all``), and checks it with
``tfmgr validate --mode strict --level content``: errors stop it before anything is
uploaded. The data then go to your repository on GIN, over SSH (a GIN token is needed once,
to create that repository: ``--gin-token``, ``GIN_TOKEN``, or asked for), which the dataset
records as its common data source ``gin-<login>`` (your GitHub login), and tfmgr checks
that GIN serves every annexed file to anyone. The dataset goes to your GitHub account over
HTTPS, with the GitHub CLI's login (no token is asked for), and a pull request proposes the
template to the Archive: its intake file, ``tpl-<ID>.toml``, names your GitHub account and
the commit to review::

    [github]
    user = "<login>"
    commit = "<the commit of the dataset that was pushed>"

Each step is recorded with the dataset (``.git/tfmanager/state.json``), in a work
directory, so a run that fails resumes where it stopped. The work directory is in the user's
cache directory unless ``--workdir`` gives another one; systems may clear caches (macOS and
HPC clusters do), so on those give a ``--workdir`` of your own, the same one on every run::

    tfmgr add MyTemplate --path tpl-MyTemplate --workdir ~/tfmgr-work

Answers are saved as soon as they are given, and ``--restart`` forgets them. Run
``tfmgr add`` again after changing the template: the intake file gets the new commit, and
the part of the pull request's description that tfmgr wrote (between
``<!-- tfmgr:begin -->`` and ``<!-- tfmgr:end -->``) is updated; the rest of the
description is left alone (a description that tfmanager 26.0 wrote, with no such markers,
is replaced while its opening lines are as tfmanager 26.0 wrote them). If the work
directory is lost after the dataset reached GitHub, the next run clones it from there and
goes on.

Exit codes: 0 success; 1 a problem you can fix (the message says how); 2 wrong arguments;
3 the environment (a missing tool or credential, the disk); 4 GitHub or GIN failed (run
again later); 70 an internal error, whose traceback goes to a log file (its path is
printed; ``TFMGR_DEBUG=1`` also prints it). ``tfmgr validate`` exits with 1 when it finds
errors and with 2 on usage and internal errors.
