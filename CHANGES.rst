Unreleased
==========
* ENH: New ``tfmanager.annex``, moved from templateflow/intake-previews: it reads where
  annexed content lives from a git-annex branch, with a hardened git and without git-annex
  (GIN repositories, registered URLs); checks with one ``HEAD`` request that a URL serves a
  key (``head``); and downloads a key's content (``download``), over HTTPS to public hosts
  only, verified against the key's size and checksum. It needs the standard library only.
* NEW: ``tfmgr doctor`` checks what ``tfmgr add`` needs, and changes nothing: the versions
  of git and git-annex, the GitHub CLI, its login to github.com and the scopes of its token,
  the git identity, SSH access to GIN, the GIN token (``--gin-token`` or ``GIN_TOKEN``, if
  given) and the free disk space. Output as text or JSON (``--format json``); the exit code
  is that of the worst finding (3 for the environment, 4 when GitHub or GIN could not be
  reached). It accepts no SSH host key: when GIN's is unknown or changed, it gives the steps
  to check it against the key that GIN's own client trusts.
* ENH: Exit codes say what went wrong: 1 a problem the user can fix, 2 usage, 3 the
  environment (a tool, a credential, the disk), 4 a remote service (worth retrying), 70 an
  internal error. An internal error prints a short message and the path of a log file with
  its traceback, where it printed the traceback and exited with 1 before; ``TFMGR_DEBUG=1``
  prints the traceback too. Failed git, gh and ssh commands are recognized by their messages
  (3 for refused credentials, 4 for network failures). ``tfmgr validate``, ``generate`` and
  ``migrate`` keep their codes; ``tfmgr validate`` logs its internal errors (still exit code
  2).
* FIX: ``tfmgr add`` pushes to GitHub over HTTPS with the GitHub CLI's login (as git's
  credential helper, ``gh auth git-credential``), and asks for no GitHub token
  (templateflow/python-manager#7): the account is the one ``gh`` is logged in to
  (``--gh-user`` and ``--gh-token`` are hidden and deprecated). Data go to GIN over SSH,
  which is checked before any work; a GIN token is asked for only when the GIN repository
  has to be created.
* ENH: ``tfmgr add`` runs the checks of ``tfmgr doctor`` before any work (``--skip-checks``
  skips them).
* ENH: The intake file of ``tfmgr add`` names the commit to review: ``commit = "<sha>"``
  under ``[github]``, the commit of the dataset pushed to GitHub. Every run updates it on
  the pull request's branch, and refreshes the block of the pull request's description
  between ``<!-- tfmgr:begin -->`` and ``<!-- tfmgr:end -->``, leaving the rest of the
  description alone. A description that tfmanager 26.0 wrote (no markers) is replaced by
  the block while it still opens as tfmanager 26.0 wrote it; the block is appended to one
  that was edited there. The open pull request is the one from the contributor's account and
  branch (not any branch of that name); a merged one is left alone.
* FIX: ``tfmgr add`` finds the contributor's fork of templateflow/templateflow by its
  parent, whatever its name, creates it if there is none, and waits until it is ready
  (templateflow/python-manager#11).
* ENH: After the upload, ``tfmgr add`` checks that GIN serves every annexed file to anyone
  (one HTTP ``HEAD`` per file), asking again a few times before it stops.
* FIX: ``tfmgr add`` records the contributor's GIN repository as the dataset's common data
  source ``gin-<login>`` (their GitHub login), where it used ``gin-src``, the name of
  TemplateFlow's GIN once the template is in the Archive. A run on a dataset that recorded
  ``gin-src`` renames it (``git annex renameremote``), and pushes the new name to GIN and
  GitHub.
* ENH: ``tfmgr add`` keeps its progress with the dataset (``.git/tfmanager/state.json``),
  and takes over the state that tfmanager 26.0 kept in the work directory. When the work
  directory is lost but the dataset is on GitHub, the next run clones it from there and
  goes on, where it created a new dataset whose history GitHub refused, and says how
  ``--workdir`` keeps the work out of the cache directory, which the system may clear.
  Answers are saved as soon as each is given.
* ENH: ``tfmgr add`` checks the template identifier offline (letters and digits); a
  template of that name in the Archive is a warning, on the first run only. The TemplateFlow
  client is no longer needed, and ``tfmanager[add]`` no longer installs it.
* ENH: ``tfmgr add`` keeps the checksums of the source files between runs while their size,
  inode and times are unchanged, instead of reading every file on every run.

26.0.1 (December 16, 2026)
==========================
First release on PyPI: ``pip install tfmanager``.

* FIX: The package metadata gave a BSD license classifier; tfmanager is Apache-2.0.
* MAINT: Tags publish to PyPI from GitHub Actions (trusted publishing), after the tests
  and an install check of the built sdist and wheel.

26.0.0 (December 15, 2026)
==========================
TemplateFlow 2.0: its rule set and validator, the files generated from metadata, and the tools
that migrated the Archive, template by template. Submissions store their data on GIN instead of
OSF. This entry gathers those of the release candidates, 26.0.0rc1 to 26.0.0rc17.

Installation.

* Python 3.13 or newer, following `SPEC 0 <https://scientific-python.org/specs/spec-0000/>`__
  (tested on 3.13 to 3.15). CI runs on pinned ``ubuntu-26.04`` runners.
* The core package no longer needs DataLad, nibabel or the TemplateFlow client: install
  ``tfmanager[add]`` to add templates, ``tfmanager[content]`` for image checks.
* ``pkg_resources`` (removed from recent setuptools) is replaced by ``importlib``.

The rule set and ``tfmgr validate``.

* New ``tfmgr validate`` checks templates (directories, Archive checkouts or skeleton zips)
  against the TemplateFlow 2.0 rule set: names in BIDS 1.11 order, layout, metadata, lookup
  tables, SPDX licenses, atlases and, with ``--level content``, image headers and values. Rules
  have stable codes (``TF101``...) and slugs; ``--mode legacy`` (the default for templates older
  than TemplateFlowVersion 2.0.0) reports naming problems as warnings. Output as text, JSON,
  GitHub annotations or Markdown; the Markdown report links each rule to its description on
  the website (https://www.templateflow.org/contributing/validation/). A path that holds no
  template (a directory must be named ``tpl-<label>``) is refused with exit code 2.
* The rule set lives in ``tfmanager/schema/`` as YAML and JSON Schema, with a vendored copy of
  the BIDS 1.11.0 schema; the website renders its documentation from them.
* Names: index values are written without leading zeros (TF117 zero-padded-index: ``res-1``,
  not ``res-01``, in file names and in the ``res`` and ``cohort`` keys of
  template_description.json). TF118 redundant-entity warns about a ``desc``, ``seg`` or
  ``label`` that tells its file apart from no other file of the template (``res``, ``den``,
  ``hemi`` and ``cohort`` aside); masks keep ``desc``, probabilistic segmentations keep
  ``label``, and ``desc-brain`` and the ``desc-tissues`` of tissue maps are always kept. New
  entity ``stat`` (just before ``desc``) and suffix ``statmap``, for maps of a statistic,
  from the BIDS statistical model derivatives draft (BEP041), as nilearn writes them.
  ``probseg`` and ``midthickness`` take ``.shape.gii``. ``docs/`` may hold markdown pages of
  the template's own (``docs/<name>.md``), which TF203 no longer reports.
* Metadata: TF321 entity-key, a key of a JSON sidecar that is an entity (``hemi``, ``label``,
  ...), is an error in TemplateFlow 2.0 and a warning before: the client indexes it as metadata
  of every file the sidecar applies to, so queries that set that entity to ``None`` miss them.
  Cohort ages say what they count from: ``age_reference`` is ``postnatal`` (the default) or
  ``postmenstrual``, also a column of the cohorts table.
* Images: TF707 not-ras, TF708 oblique, TF709 storage-dtype (anatomical images only),
  TF710 image-units and TF711 unreadable-image. Three checks mark values lost when an image
  was written: TF712 constant-image (an error: every voxel stores the same value), TF713
  type-limits (voxels of an unscaled integer image at the limits of its type) and TF714
  few-levels (an anatomical image with fewer than 128 distinct values, or fewer than 300
  spread over a range of at least twice their number). TF715 label-storage warns about a
  ``dseg`` not stored as int16, or a mask not stored as uint8, without scaling. TF716
  label-gifti-type warns about a ``.label.gii`` DataArray not stored as ``NIFTI_TYPE_INT32``
  labels with Intent ``NIFTI_INTENT_LABEL`` (GIFTI 1.0, section 13.3).
* Licenses: the Archive holds, in its own ``docs/licenses/``, the texts of the licenses of the
  SPDX License List whose text names no copyright holder (CC-BY-4.0, CC0-1.0,
  GPL-2.0-or-later and the like); a template holds the texts of its ``LicenseRef-`` licenses
  and of licenses that name their holder (MIT, BSD-3-Clause and the like). TF506 asks for
  those only, TF507 warns about a template's copy of a text the Archive holds, and, on the
  Archive, TF805 reports a text it lacks and TF806 a text no template uses or that belongs to a
  template. TF508 (a software license on image data) is a warning in both modes; it covers
  GPL, LGPL and AGPL, and MIT, BSD, Apache, MPL, ISC, 0BSD, Zlib, EPL, Artistic, BSL-1.0 and
  EUPL licenses.
* Atlases: TF609 orphan-atlas-page warns about a page in ``docs/atlases/`` that is the
  ``readme`` of no atlas in the atlases table.
* TemplateFlow URIs: ``tf::<path>`` names a file of the Archive by its path from the Archive's
  root, ``tf:<label>:<path>`` a file of a template, as BIDS URIs do for datasets. TF342 reports
  a malformed URI in a template's Markdown pages or ``LICENSE``; on the Archive, TF807 a URI
  that names no file, and TF808 a page of the Archive's ``docs/atlases/`` that describes an
  atlas fewer than two templates hold, or that no template page points to. An atlas that two
  or more templates hold is described once, in the Archive.
* The Archive's ``renames.tsv`` (TF804 renames-table) has the two columns the template action
  writes, ``old_path`` and ``new_path``, where ``new_path`` is the current path, ``n/a``
  (removed, still served) or ``purge`` (removed from S3); the check covers the header,
  duplicates, paths outside the template, old paths that still exist, new paths that do not,
  and old paths pointing at other old paths. TF112 says whether a listed file was renamed,
  removed or purged.

``tfmgr sanitize`` and ``tfmgr add``.

* ``tfmgr sanitize`` becomes a linter of the image rules (the ``TF7xx`` codes): ``--check``
  (the default) lists the problems, ``--fix`` applies the safe fixes (values and world
  coordinates kept), ``--fix-unsafe`` also those that rescale, round or move. Labels go to the
  type TF715 asks for when they are whole numbers it holds; scaled labels that read off whole
  numbers are rounded only with ``--fix-unsafe``. The silent int16 cast, probseg rescaling and
  intensity normalization are gone, and the swapped ``--force-dtype``/``--deoblique`` options
  with them.
* ``tfmgr add`` stores the template's data on GIN: it creates a GIN sibling (``--gin-token`` /
  ``GIN_TOKEN``), publishes it as the dataset's common data source (``gin-src``), and pushes the
  data there before publishing the dataset on GitHub. OSF no longer accepts uploads: the OSF
  options are gone, and so are the OSF-only commands ``push``, ``get`` and ``geturls`` and the
  ``datalad-osf`` and ``osfclient`` dependencies.
* ``tfmgr add`` copies the template without changing it, writes its generated files, and
  validates it strictly (images included) before uploading anything. It records each step in
  a work directory (``--workdir``, by default in the user cache directory), so a failed run
  resumes where it stopped, and failing commands stop it. It reconfigures existing GIN and
  GitHub siblings instead of replacing them, opens the pull request with ``gh`` (``hub`` is no
  longer needed), names the intake file ``tpl-<ID>.toml``, honours ``--nprocs``, asks for an
  SPDX license identifier, and writes the ``SPDX-License-Identifier`` header. Its pull request
  and its output give the address of the template's preview
  (https://www.templateflow.org/intake-previews/templates/<ID>/), built once a day and online
  after a maintainer approves the upload.

``tfmgr generate``.

* New command ``tfmgr generate atlases|cohorts|templates|dataset|all [--check] [PATH]`` writes
  the files generated from metadata: the atlas descriptions and the cohorts table of a
  template, and templates.tsv and dataset_description.json at the root of the Archive.
  dataset_description.json follows BIDS 1.11 (``DatasetType: derivative``,
  ``License: LicenseRef-TemplateFlow-PerTemplate``), and its ``TemplateFlowVersion`` becomes
  2.0.0 once every template is at 2.0.0. ``--check`` changes nothing and exits with 1 when
  there are files to write.

``tfmgr migrate``: the migration of the Archive to TemplateFlow 2.0.

* ``tfmgr migrate plan (-t tpl-<label> | --all) --source ZIP|DIR -o OUT`` writes, for each
  template, ``plan.json`` (what ``apply`` reads: fingerprints and manifests of the base and the
  result, the renames with their rules, the text and git blob of each file written, the
  findings, the validation it predicts and the two commit messages), ``plan.md`` (the complete
  plan, with diffs, for review), ``pr.md`` (the body of the template's pull request, within
  GitHub's limit) and ``renames.tsv``, and exits with 1 when a plan is blocked. ``--headers``
  and ``--labels`` add facts read later, ``--authored DIR`` adds files written by hand
  (``DIR/tpl-<label>/<path>``), ``--config`` replaces the shipped config, and
  ``--legacy-skeleton ZIP`` gives the names released clients know.
* ``tfmgr migrate apply PLAN DIR`` builds two commits with git plumbing, the file names and
  then the metadata (a commit that would change nothing is left out), checks them
  (fingerprints, annex keys, only planned paths changed, the validation predicted) and only
  then creates and checks out the branch ``migrate/2.0.0``. It refuses a blocked plan, a
  checkout that is not the plan's base (listing what differs), changes in the worktree, an
  existing branch, an ``adjusted/`` branch and unlocked annexed files; it rolls back on
  failure and never pushes. ``--dry-run`` builds the commits in a temporary object store.
  ``tfmgr migrate verify PLAN DIR [--ref REF]`` checks a commit, such as a rebased pull
  request, against the plan. A CI job runs these tests with git-annex.
* ``tfmgr migrate headers`` and ``tfmgr migrate labels`` (``ARCHIVE [--needs]``) read, with
  nibabel, the facts the migration needs from an Archive checkout whose image data are
  present (``--needs`` lists the files to fetch): the grid of every volume, the volumes of 4D
  probabilistic segmentations and GIFTI intents; the label values of every segmentation and
  the label tables of GIFTI files. Their tables are keyed by md5 and shipped with tfmanager
  (``migrate/data/``), so plans need no image data. Snapshots of templates, from the v2
  skeleton zip or from a checkout, have the same fingerprint.
* Names (``tfmanager.migrate.names``): rules R01 to R22, then R99, rename the files of a
  template from its snapshot, the header facts and the decisions of the config (atlas labels,
  renames of single templates, ``res`` keys). Every volume takes the ``res`` key of its grid:
  blocks that no file matches are rebuilt from their files, volumes off their block take a new
  key, cohorts share a new key when their grids differ only in the origin, and files that a
  decision removes take none. A probabilistic segmentation of one volume names its class with
  ``label`` (R21); a ``dseg`` volume with ``stat-<x>`` becomes a ``statmap`` (R10); a file
  renamed onto a copy with the same bytes merges into it (R22). Findings M101 to M114 block a
  plan (uncovered names come with a decision to fill in), and ``migrate.renames`` merges and
  checks a template's ``.renames.tsv`` as the template action reads it. A config entry may
  remove one file by its old path. A test pins the renames of the Archive
  (``tests/data/renames-2.0.0.tsv``).
* Content (``tfmanager.migrate.content``): references to renamed files follow them in JSON
  files (T05); template_description.json takes ``res`` blocks that fit its files' headers,
  ``RRID:`` prefixes, ``Funding`` as a list, cohort ages as ``[min, max]`` and Authors and
  Curators as "Family I" (T06); files written by hand (T10), the generated files (T08) and
  ``.gitattributes`` (T09) are written; and, only when the result passes the validator in
  strict mode, the versions change and CHANGES gets a 2.0.0 entry (T11) that lists the
  renames, the license changes, the fields the config's edits correct and the files written
  by hand. A renamed file whose bytes change gets an ``n/a`` row, so its old name keeps its old
  bytes. The config's ``edits`` correct fields of JSON files and may create sidecars. A test
  pins the ``res`` blocks of the migrated Archive (``tests/data/res-2.0.0.tsv``).
* Tables (``tfmanager.migrate.lookups``): lookup tables take the BIDS columns ``index``,
  ``name``, ``abbreviation``, ``color`` (``#rrggbb``) and ``mapping``, in UTF-8 with tabs and
  ``n/a``, rows sorted by index (T01). The config's ``tables.layouts`` say how each other
  layout converts and describe the columns it keeps in the table's JSON sidecar; the fsaverage
  tables are rebuilt from the label tables of their GIFTI files. ``tables.sources`` writes
  tables from cited upstream files (T02), and ``participants`` converts participants tables to
  ``participant_id`` (``sub-`` and the letters and digits of the original, kept in
  ``source_id``), merging the rows of a participant imaged more than once, or gives a template
  one from a cited upstream list (T03). Every lookup table is checked against its images:
  label values without a row (M206) and, for 4D probabilistic segmentations, rows that are not
  the volumes 1 to N block a plan; segmentations without a table (M202), rows that label
  nothing (M207) and values stored as non-integers (M208) are notes.
* Licenses (``tfmanager.migrate.licensing``, T07): template_description.json takes the SPDX
  ``License``; LICENSE starts with its ``SPDX-License-Identifier`` line, and missing LICENSE
  files are written from the license texts; the ``License`` of JSON sidecars and the
  ``license`` of rows of the atlases table follow their atlas or files; and a template's
  ``docs/licenses/`` gets the texts it holds. A template or sidecar without an entry keeps its
  License (M203); a license without a text blocks a plan (M211).
* Atlases (``tfmanager.migrate.atlases``, T04): the config gives a row of
  ``tpl-<label>_atlases.tsv`` for each atlas, citing its sources, with the license of its
  entry; ``readme`` is ``docs/atlases/<label>.md`` when the template has that page or it is
  written by hand. The sidecars of an atlas in the table lose the fields of the atlas as a
  whole, which its generated ``atlas-<label>_description.json`` holds. An atlas without a row
  keeps its sidecars (M212).
* A plan simulates the legacy skeleton the superdataset builds (M301, blocking): every name
  that released clients know must stay, with the rule of templateflow/templateflow#219 for
  files merged into another. Without ``--legacy-skeleton``, the gate checks every name the
  skeleton may list (the template's files and the old paths of its rows).
* ``plan.md`` and ``pr.md`` list the files of ``scripts/``, which the migration leaves as they
  are, with the old names they contain (``plan.json``: ``scripts``): names written in full,
  names with placeholders (``{...}``, ``%s``, ``$var``, ``*``) that match old names and not
  their new names, and pieces of old names that no new name has (``atlas-v3``, ``dparc``),
  with what the renames make of them.
* New internals: ``GitTree`` reads a template from a git commit without checking it out,
  ``collect_archive`` gathers what the Archive's files and checks need from its templates, and
  ``renames_problems`` checks a root renames table from its text.

The migration config (``migrate/config/2.0.0.yaml``) holds the decisions for the 30 templates of
the Archive, reviewed template by template, each citing its sources.

* ``licenses.table``: the license of each template, atlas and subset of files, with its
  upstream statement (URL, a verbatim quote, the evidence saved on 2026-12-05) or the note that
  there is none and TemplateFlow's assertion stands; the texts tfmanager does not bundle are
  under ``migrate/config/licenses/``, each with its URL and sha256. The license notes of CerebrA
  and dhcpVol name the authors' GIN repositories.
* ``atlases``: a row for each of the 35 atlases (name, description, authors, curators,
  references). ``tables``: 24 tables under ``migrate/config/tables/``, each written from a cited
  upstream file (FSL, FreeSurfer, HCP Pipelines, Mindboggle, the authors of MouseIn, the UNC
  infant atlases and the Waxholm Space atlas, with their sha256) or, for the order of 4D
  probabilistic segmentations and for tissue maps, from the data and the papers: the 54
  segmentations without a lookup table get one, and the MNI152NLin6Asym Harvard-Oxford tables
  are rebuilt (closes templateflow/templateflow#203). The lookup tables of CerebrA and
  Goerzen2020 name their hemisphere column ``hemisphere``.
* Renames and removals the config decides, among them: WHS's ``res-2`` ``atlas-v3`` image (a
  tissue map) becomes ``desc-tissues``, and its ``atlas-v3`` brain masks ``desc-v2brain`` and
  ``atlas-Osen2019_desc-brain``; WHS's and VALiDATe29's T2*-weighted images become
  ``T2starw``; SUIT's ``sulc.shape.gii`` becomes ``curv.shape.gii``, and its Buckner2011
  confidence maps ``seg-7n_res-1_stat-confidence_statmap`` and ``seg-17n_...``; MouseIn's
  CCFv3 regions become ``seg-v1``; MNI152NLin6Asym's dilated brain mask becomes
  ``res-2_desc-dilBrain_mask``; fsaverage6's average T1 becomes ``res-1_desc-fsaverage6_T1w``.
  Removed (rows ``n/a``), among them: NKI's ``template_sample.tsv``, UNCInfant's three
  ``label-cerebrum_probseg``, MNI152NLin6Asym's transform named from MNI152NLin2009cAsym and
  its five DiFuMo images with their tables, MNI152NLin2009cAsym's OASISTRT20 affine and two
  head masks, and fsaverage's ``seg-aparc_dseg.tsv``.
* Metadata corrections, among them: ``Authors`` as the cited papers or records give them
  (MNIInfant, NKI, OASIS30ANTs, PNC, dhcpAsym); the ``RRID`` of the NIHPD templates
  (``RRID:SCR_008795`` for MNIInfant, ``RRID:SCR_008794`` for MNIPediatricAsym), and none for
  MNI152NLin6Asym (FSL's was the software's); ANIMAL+INSECT dropped from the
  ``ReferencesAndLinks`` of MNI152NLin2009aAsym, MNI152NLin2009bAsym, MNI152NLin2009bSym,
  MNI152NLin2009cAsym and MNIPediatricAsym; MNI152NLin6Sym's
  links to the MNI page; ``age_reference: postmenstrual`` for UNCInfant, dhcpVol, dhcpAsym
  and dhcpSym; the cohorts of RESILIENT and UNCInfant; PNC's participants table (120
  identifiers from PennBBL); NMT31Sym's funding and the D99 and SARM rows; the sidecars of
  the space-fsaverage spheres of dhcpAsym (from NiBabies); the Harvard-Oxford tables of
  MNI152NLin6Asym (FSL's reference points as voxels of the RAS ``res-2`` grid) and of
  MNI152NLin2009cAsym; MASSP20 as the MASSP 2.0 younger atlas; Lausanne2018 as the Connectome
  Mapper's symmetric version (CMTKLIB-data v1.1); Schaefer2018's rows at CBIG's commit
  634f676, with Kong et al. (2021) in fsaverage.

Documentation.

* New page, *Migration to TemplateFlow 2.0*: what changes for the users of the Archive, how a
  template is migrated, the config, and every rename rule, content transform and finding of a
  plan, with examples from the Archive. A test keeps the page and the code in step.
* The documentation builds on Python 3.13 with tfmanager installed, and fails on warnings;
  ``docs/requirements.txt`` and the ``doc`` extra list only what the build uses.

20.0.0a0 (April 24, 2020)
=========================
First Alpha release.