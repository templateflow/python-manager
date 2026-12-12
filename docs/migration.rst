.. _migration:

Migration to TemplateFlow 2.0
=============================

TemplateFlow 2.0 names the files of the Archive as BIDS 1.11 does, and describes each
template with SPDX licenses, a table of its atlases, BIDS lookup tables and a README.
``tfmgr migrate`` moves each template there. It *plans* the migration of a template from
its files, the facts of their headers and the decisions of its config, without image data,
and it *applies* the plan to a checkout of the template as git commits, which become the
template's pull request. ``tfmgr`` never pushes.

This page says what changes for the users of the Archive, how a template is migrated, and
what each code of a plan means: rename rules (R), content transforms (T) and findings (M).
The commands are described in :doc:`usage`.

What users see
--------------

Every file the migration renames or removes gets a row in the template's ``.renames.tsv``
(columns ``old_path`` and ``new_path``). The template's action checks the table, and copies
its rows into the ``renames.tsv`` of the superdataset.

Rename rows
    The file keeps its bytes under its new name. Its old S3 key keeps serving it (the
    template action stores the current content of the new name under the old key), and
    the legacy skeleton, which released clients read, keeps listing the old name. The
    Python client 26.0 finds the file by its old name, with a ``TemplateFlowAliasWarning``
    that gives the query to use instead, until its version 27.0.

``n/a`` rows
    The file was removed, or renamed and its bytes changed (policy ``content_change:
    freeze``). Its old S3 key keeps serving its last old bytes, and the legacy skeleton keeps
    listing its old name. The client 26.0 serves it, with a warning, until its version 27.0.

Files that keep their name
    ``template_description.json``, ``LICENSE``, ``CHANGES`` and the JSON sidecars that keep
    their name change for every client. ``plan.md`` lists them under *Impact*.

New files
    The atlases and cohorts tables, the atlas descriptions and ``docs/`` are listed in the
    v2 skeleton only, which clients read from version 26.0.

The migration writes no ``purge`` rows: no file leaves S3.

.. important::

   A later change to a file that has a rename row also changes what its old name serves,
   because the template action stores the current content of the new name under the old
   key. To keep the old bytes for released clients, turn the file's row into ``n/a`` in
   the same pull request.

Migrating a template
--------------------

The steps for a template ``tpl-X``, checked out at ``path/to/tpl-X``:

1. **Facts.** Plans need no image data: the facts of image headers and the label values of
   segmentations are shipped with tfmanager (``migrate/data/``), keyed by md5. When files
   of the template changed since (findings M110 and M111), read their facts again from a
   checkout of the Archive whose data are present:

   .. code-block:: shell

      tfmgr migrate headers -t tpl-X --needs path/to/templateflow
      tfmgr migrate labels -t tpl-X --needs path/to/templateflow
      # fetch the files they list (datalad get), then:
      tfmgr migrate headers -t tpl-X -o headers.tsv path/to/templateflow
      tfmgr migrate labels -t tpl-X -o labels/ path/to/templateflow

2. **Plan.**

   .. code-block:: shell

      tfmgr migrate plan -t tpl-X --source path/to/tpl-X -o plans/ \
          --authored authored/ --legacy-skeleton templateflow-skel.zip

   ``--source`` also takes the v2 skeleton zip of the Python client, or a checkout of the
   Archive (``--all`` plans every template). ``--authored`` adds the files written by hand,
   as ``authored/tpl-X/README.md`` or ``authored/tpl-X/docs/...``; ``--headers`` and
   ``--labels`` add the facts of step 1; ``--legacy-skeleton`` gives M301 the exact names
   that released clients know. The command writes ``plans/tpl-X/plan.json`` (what
   ``apply`` reads), ``plan.md`` (the complete plan, for review), ``pr.md`` (the body of
   the pull request) and ``renames.tsv`` (the template's ``.renames.tsv`` after the
   migration). It exits with 1 when the plan is blocked.

3. **Review** ``plan.md``. A blocked plan lists its blocking findings under *Needs a
   decision*, most of them with a decision to complete and add to the config (`The
   config`_); *Notes* lists the findings that do not block. Then come the decisions of the
   config that the plan used, the renames by rule, the diff of every file written, the
   files of ``scripts/``, the diff of ``.renames.tsv``, the strict validation before and
   after, and the impact on users.

   The migration leaves ``scripts/`` as it is: its scripts made the 1.x files and write
   their names. *Scripts* (in ``plan.md`` and ``pr.md``) lists each of them with what, in
   its lines, refers to files that the migration renames or removes:

   * names of such files, as literal text, with their new names;
   * names with placeholders (``{...}``, ``%s``, ``$var``, ``${var}``, ``*``) that a script
     fills in when it runs: listed when one matches the old name of a renamed file and not
     its new name, or the old name of a removed file and no name of the result, with the
     number of old names it matches and one of them;
   * pieces of old names (an entity, a suffix or an extension, such as ``atlas-v3`` or
     ``dparc``) that no name of the result has, with what the renames make of them.

   Names that a script puts together in other ways (strings joined at run time, variables
   alone) are not checked.

4. **Apply.**

   .. code-block:: shell

      tfmgr migrate apply plans/tpl-X/plan.json path/to/tpl-X

   It refuses a blocked plan, a checkout that is not the one the plan was made from (it
   lists the files that differ), changes in the worktree, an existing branch, an
   ``adjusted/`` branch of git-annex and unlocked annexed files. It builds two commits
   without touching HEAD or the worktree: the file names (renamed files keep their blobs,
   so annexed files keep their keys), then the metadata (the files written,
   ``.gitattributes`` and the final ``.renames.tsv``). A commit that would change nothing
   is left out, and a plan that changes nothing is refused. It checks the commits
   (fingerprints, annex keys, only planned paths changed, the validation the plan
   predicted), and only then creates the branch ``migrate/2.0.0`` and checks it out. On
   any failure, it switches back and deletes the branch. ``--dry-run`` builds and checks
   the commits in a temporary object store, and keeps nothing.

5. **Pull request.** Push the branch (``git push origin migrate/2.0.0``), open the pull
   request with ``pr.md`` as its body, and replay its rows through the compatibility tests
   of the Python client (``tests/compat`` of templateflow/python-client, with
   ``TEMPLATEFLOW_COMPAT_RENAMES`` and ``TEMPLATEFLOW_COMPAT_TEMPLATE``).

6. **Verify** the branch again after a rebase:

   .. code-block:: shell

      tfmgr migrate verify plans/tpl-X/plan.json path/to/tpl-X --ref HEAD

   It checks that the commit is the plan's result, that its ``.renames.tsv`` passes the
   checks of the template action, and that it validates as the plan predicted.

``plan.json`` records the sha256 of every input (the source, the config, the facts and the
files written by hand), and each commit carries a ``Migration-Plan`` trailer with the
sha256 of its ``plan.json``.

When a template moves to 2.0
----------------------------

A template's ``TemplateFlowVersion`` becomes 2.0.0, and its ``BIDSVersion`` 1.11.0, only
when the result of its plan passes ``tfmgr validate`` in strict mode at the metadata level
(policy ``flip: when-clean``); its CHANGES then gets a 2.0.0 entry (T11). Otherwise the plan
reports M205, and the versions and CHANGES stay as they are: the template still takes its
new names and metadata, and a later plan, once the missing files are written (most often
README.md), moves it to 2.0. Planning a migrated template again renames nothing, because
the rules only match names from before 2.0, so that plan makes the metadata commit only
(use ``--branch`` if ``migrate/2.0.0`` still exists).

The ``dataset_description.json`` of the Archive moves to 2.0.0 (``tfmgr generate
dataset``) once every template has.

The config
----------

The decisions of the migration are in ``tfmanager/migrate/config/2.0.0.yaml``, shipped
with tfmanager and checked against ``schema.json`` before use. Each decision says why,
citing its evidence, and a plan reports a decision that no longer matches the files it was
written for (M108). Decisions change through pull requests on tfmanager; ``tfmgr migrate
plan --config FILE`` tries a change first.

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Section
     - Decides
   * - ``policies``
     - ``res_key: zoom`` (R11, R12, R19), ``content_change: freeze`` (rows) and
       ``flip: when-clean`` (versions).
   * - ``gitattributes``
     - The ``.gitattributes`` of every template (T09).
   * - ``atlas_labels``
     - Atlas labels that change (R01).
   * - ``renames``
     - Names of files that no rule covers, and files to remove: ``match`` selects files of
       one template by entity, suffix and extension, ``set`` writes entities, suffix and
       extension, ``remove: true`` removes them (``n/a`` rows), and ``count`` says how many
       files it matches. ``path`` with ``remove: true`` removes one file by its old path,
       also a file with no BIDS name.
   * - ``res_assign``
     - The ``res`` key of single files (M109, and files whose grid is known to be wrong).
   * - ``edits``
     - Fields to set or remove in JSON files after the renames; ``create: true`` writes a
       new sidecar.
   * - ``tables``
     - ``layouts``: how each layout of lookup tables converts (T01). ``sources``: tables
       written from cited upstream files, kept under ``migrate/config/tables/`` (T02).
   * - ``participants``
     - The participants tables (T03). ``file`` gives a template that has none a table from
       a cited upstream list, kept under ``migrate/config/participants/``.
   * - ``licenses``
     - ``table``: the license of each template, atlas and subset of files, citing its
       upstream statement (T07). ``texts``: license texts that tfmanager does not bundle,
       kept under ``migrate/config/licenses/``.
   * - ``atlases``
     - The rows of the atlases tables (T04).

Rename rules
------------

Each file goes through the config's ``renames`` decisions about its template, then the
rules in the order of their codes; R99 comes last. A file without a BIDS name is renamed by R15
only. The ``res`` rules (R11, R12, R16 for ``res``, R19) are computed for the whole
template first, from the header facts and the ``res`` blocks of
``template_description.json``. The examples come from the Archive.

``R01`` Atlas labels that are versions or typos become names
    The config's ``atlas_labels``: WHS ``atlas-v3`` becomes ``atlas-Osen2019``, Fischer344
    ``atlas-v4`` becomes ``atlas-Goerzen2020``, and ``CerebA`` becomes ``CerebrA``.

    .. code-block:: text

       tpl-Fischer344_atlas-v4_dseg.tsv
       tpl-Fischer344_atlas-Goerzen2020_dseg.tsv

``R02`` ``desc-DKT31`` is an atlas
    ``desc-DKT31`` becomes ``atlas-DKT31``.

    .. code-block:: text

       tpl-MNI152NLin2009cAsym_res-02_desc-DKT31_dseg.nii.gz
       tpl-MNI152NLin2009cAsym_atlas-DKT31_res-2_dseg.nii.gz

``R03`` Schaefer parcellations
    ``desc-<N>Parcels<M>Networks`` becomes ``seg-<M>n_scale-<N>``.

    .. code-block:: text

       tpl-MNI152NLin6Asym_atlas-Schaefer2018_desc-100Parcels7Networks_dseg.tsv
       tpl-MNI152NLin6Asym_atlas-Schaefer2018_seg-7n_scale-100_dseg.tsv

``R04`` DiFuMo dimensions
    ``desc-<N>dimensions`` becomes ``scale-<N>``.

    .. code-block:: text

       tpl-MNI152NLin6Asym_atlas-DiFuMo_desc-64dimensions_probseg.tsv
       tpl-MNI152NLin6Asym_atlas-DiFuMo_scale-64_probseg.tsv

``R05`` Levels of atlas hierarchies
    ``desc-level<N>`` becomes ``scale-<N>``.

    .. code-block:: text

       tpl-NMT31Sym_atlas-SARM_desc-level1_dseg.tsv
       tpl-NMT31Sym_atlas-SARM_scale-1_dseg.tsv

``R06`` Harvard-Oxford thresholds
    ``desc-th<N>`` becomes ``seg-th<N>``.

    .. code-block:: text

       tpl-MNI152NLin6Asym_res-01_atlas-HOCPA_desc-th0_dseg.nii.gz
       tpl-MNI152NLin6Asym_atlas-HOCPA_seg-th0_res-1_dseg.nii.gz

``R07`` Tissue classes are labels
    ``desc-CSF``, ``desc-GM`` and ``desc-WM`` become ``label-``; masks keep ``desc``.

    .. code-block:: text

       tpl-MouseIn_res-1_desc-GM_probseg.nii.gz
       tpl-MouseIn_res-1_label-GM_probseg.nii.gz

``R08`` Subcortical gray matter
    ``label-SCGM`` becomes ``label-SGM``, the BIDS label.

    .. code-block:: text

       tpl-PNC_res-01_label-SCGM_probseg.nii.gz
       tpl-PNC_res-1_label-SGM_probseg.nii.gz

``R09`` Masks say what they cover with ``desc``
    ``label-<x>_mask`` becomes ``desc-<x>_mask``.

    .. code-block:: text

       tpl-UNCInfant_cohort-1_label-brain_mask.nii.gz
       tpl-UNCInfant_cohort-1_res-1_desc-brain_mask.nii.gz

``R10`` A map of a statistic is a ``statmap``
    A ``dseg`` with ``stat-<x>`` holds the values of a statistic, not labels: its suffix
    becomes ``statmap``, for the files a ``statmap`` can be. A volume becomes a ``statmap``;
    a table or a label GIFTI with ``stat-<x>`` keeps its suffix. A JSON sidecar follows the
    data files it applies to (BIDS inheritance): it keeps ``dseg`` when they are tables or
    label GIFTIs only, and becomes a ``statmap`` sidecar otherwise, also when it applies to
    no file. A sidecar that applies to both kinds is ``M114``. Neither ``stat``
    nor ``statmap`` is in BIDS 1.11; TemplateFlow takes them from the BIDS statistical model
    derivatives draft (BEP041), as nilearn writes them.

    .. code-block:: text

       tpl-SUIT_atlas-Buckner2011_seg-7n_stat-confidence_dseg.nii.gz
       tpl-SUIT_atlas-Buckner2011_seg-7n_res-1_stat-confidence_statmap.nii.gz

``R11`` ``res`` keys that are not indexes
    A key such as ``iso4mm`` follows the policy ``res_key: zoom``: the voxel size when it
    is an integer, isotropic and free, otherwise the smallest free index. The key of the
    ``res`` block changes with it.

    .. code-block:: text

       tpl-MNI152NLin2009cSym_res-iso4mm_desc-face_mask.nii.gz
       tpl-MNI152NLin2009cSym_res-4_desc-face_mask.nii.gz

``R12`` Volumes without ``res``
    A volume without ``res`` takes the key of the block its grid matches (shape, voxel
    size and origin, compared as TF701 does), or a new key (policy ``res_key: zoom``).
    Cohorts whose grids differ only in their origin share a new key: a cohort without a
    file that names the key joins the key the other cohorts' files name, with an origin of
    its own.

    .. code-block:: text

       tpl-SUIT_T1w.nii.gz
       tpl-SUIT_res-1_T1w.nii.gz

``R13`` Boundary meshes of atlas labels
    A ``.label.gii`` file with ``label`` and no suffix, whose content is a mesh (a pointset
    and its triangles, M112 otherwise), becomes ``_boundary.surf.gii``; ``desc-k<N>``
    goes.

    .. code-block:: text

       tpl-NMT31Sym_atlas-CHARM_label-frontal_scale-1.label.gii
       tpl-NMT31Sym_atlas-CHARM_scale-1_label-frontal_boundary.surf.gii

``R14`` ``PET`` becomes ``pet``
    The suffix in lower case, as BIDS writes it.

    .. code-block:: text

       tpl-MNI152Lin_desc-SPM12_res-02_PET.nii.gz
       tpl-MNI152Lin_res-3_desc-SPM12_pet.nii.gz

``R15`` Participants tables
    ``template_sample.tsv`` becomes ``tpl-<label>_participants.tsv`` (its content: T03).

    .. code-block:: text

       template_sample.tsv
       tpl-OASIS30ANTs_participants.tsv

``R16`` Index values are not zero-padded
    ``res``, ``cohort``, ``scale`` and ``inv`` values lose their leading zeros, in file
    names and in the ``res`` keys of ``template_description.json`` (TF117).

    .. code-block:: text

       tpl-NKI_res-01_T1w.nii.gz
       tpl-NKI_res-1_T1w.nii.gz

``R17`` ``dparc.label.gii`` files are cortex masks
    The suffix ``dparc`` becomes ``mask``.

    .. code-block:: text

       tpl-onavg_hemi-L_den-10k_desc-cortex_dparc.label.gii
       tpl-onavg_hemi-L_den-10k_desc-cortex_mask.label.gii

``R18`` Surface data are ``.shape.gii``
    ``myelinmap.func.gii`` becomes ``myelinmap.shape.gii``.

    .. code-block:: text

       tpl-dhcpAsym_cohort-36_hemi-L_den-32k_myelinmap.func.gii
       tpl-dhcpAsym_cohort-36_hemi-L_den-32k_myelinmap.shape.gii

``R19`` Volumes off the grid of their block
    A volume whose grid differs from the block of its key takes the key of the block its
    grid matches, or a new key. Files of different cohorts whose grids differ only in their
    origin share a new key, and each cohort keeps its own origin.

    .. code-block:: text

       tpl-NKI_res-01_label-WM_probseg.nii.gz
       tpl-NKI_res-2_label-WM_probseg.nii.gz

``R20`` Lookup tables do not depend on a grid
    Lookup tables (``_dseg.tsv``, ``_probseg.tsv``) lose ``res``.

    .. code-block:: text

       tpl-MNI152NLin2009cAsym_res-01_atlas-MASSP20_dseg.tsv
       tpl-MNI152NLin2009cAsym_atlas-MASSP20_dseg.tsv

``R21`` A probabilistic segmentation of one volume names its class with ``label``
    ``desc-<x>`` becomes ``label-<x>`` when the header facts say the image has one volume.

    .. code-block:: text

       tpl-WHS_res-2_desc-brain_probseg.nii.gz
       tpl-WHS_res-2_label-brain_probseg.nii.gz

``R22`` Copies merge
    A file renamed onto the name of a file with the same bytes (a copy kept for an older
    name) merges into it: the copy goes, and its row points at the file. In
    MNI152NLin2009cAsym, ``res-01_desc-brain_probseg`` (R16, R21) merges into the new name
    of ``res-01_label-brain_probseg``.

``R99`` Entity order
    Entities are written in the order of the rule set: ``tpl``, ``cohort``, ``inv``,
    ``hemi``, ``space``, ``atlas``, ``seg``, ``scale``, ``res``, ``den``, ``label``,
    ``from``, ``to``, ``mode``, ``stat``, ``desc``.

    .. code-block:: text

       tpl-MouseIn_res-1_inv-1_MP2RAGE.nii.gz
       tpl-MouseIn_inv-1_res-1_MP2RAGE.nii.gz

The new names must pass the naming checks of ``tfmgr validate`` in strict mode (M101), be
unique (M103, M104), stay in their directory (M107), and use no old name of the renames
table (M105) nor a path that the legacy skeleton leaves out (M106).

Content transforms
------------------

The transforms read the files after the renames and write text files only; annexed files
keep their content. JSON files are written again only when their data change. They run in
the order T05, T01 to T03, T06, T04, T07, T10, T08, T09, then T11 with the flip.

``T01`` Lookup tables in BIDS form
    Lookup tables take the BIDS columns ``index``, ``name``, ``abbreviation``, ``color``
    (``#rrggbb``) and ``mapping``, in UTF-8 with tabs and ``n/a``, rows sorted by index.
    The config's ``tables.layouts`` say how each other layout converts, and describe the
    columns it keeps in the table's JSON sidecar. The fsaverage tables are rebuilt from the
    label tables of their GIFTI files.

``T02`` Lookup tables from their upstream source
    The config's ``tables.sources`` write tables from cited upstream files (URL, version,
    sha256, and the conversion in words): the segmentations without a table, and the order
    of the volumes of 4D probabilistic segmentations.

``T03`` Participants tables
    ``participant_id`` is ``sub-`` and the letters and digits of the original identifier,
    kept in ``source_id``; the rows of a participant imaged more than once merge, and
    ``tpl-<label>_participants.json`` describes the columns (config ``participants``). A
    template with no table gets one from the upstream list its config entry cites.

``T04`` The atlases table
    ``tpl-<label>_atlases.tsv`` gets one row per atlas of the template, from the config's
    cited ``atlases`` rows, with the license of the atlas's ``licenses`` entry. An atlas
    with a page, ``docs/atlases/<label>.md`` (in the template or in ``--authored``), gets
    its path in ``readme``. The JSON sidecars of the atlas's files lose the fields of the
    atlas as a whole, which the generated ``atlas-<label>_description.json`` holds (T08).
    The description of an atlas that two or more templates hold is the Archive's,
    ``tf::docs/atlases/<label>.md``; the page of each template points to it with that
    TemplateFlow URI and describes the template's own files (TF807, TF808).

    A TemplateFlow URI names a file as a BIDS URI does: ``tf::<path>`` a file of the
    Archive, by its path from the Archive's root, and ``tf:<label>:<path>`` a file of
    ``tpl-<label>``, by its path from the template's directory (TF342).

``T05`` References follow the renames
    In JSON files, ``bids::`` URIs and file names follow the renames, and so do the keys
    of ``Resolution``; paths into a TemplateFlow cache become ``bids::`` URIs. The config's
    ``edits`` then set or remove fields, and create sidecars.

``T06`` ``template_description.json``
    ``res`` blocks that fit the files' headers (R11, R12, R16, R19; a block that no file
    of its key matches is rebuilt from those files, when most of them share one grid), the
    ``RRID:`` prefix,
    ``Funding`` as a list, cohort ages as ``[min, max]`` with their ``units``, DOIs as URLs,
    and Authors and Curators written "Family I". With the flip, ``BIDSVersion`` 1.11.0 and
    ``TemplateFlowVersion`` 2.0.0.

``T07`` Licenses
    From the config's ``licenses.table``: the SPDX ``License`` of the template, a
    ``LICENSE`` that starts with its ``SPDX-License-Identifier`` line (written from the
    license's text when missing), the ``License`` of JSON sidecars, and
    ``docs/licenses/<id>.txt`` for each other license in use, unless the Archive holds its
    text (``tf::docs/licenses/<id>.txt``: the licenses of the SPDX License List whose text
    names no copyright holder).

``T08`` Generated files
    The atlas descriptions and the cohorts table, as ``tfmgr generate`` writes them; a
    stale atlas description is deleted.

``T09`` ``.gitattributes``
    The config's text: binary files and GIFTI files in the annex; JSON, TSV, Markdown and
    text files, ``LICENSE`` and ``CHANGES`` in git.

``T10`` Files written by hand
    The files of ``--authored``: ``README.md``, ``docs/atlases/<label>.md`` and others.

``T11`` A 2.0.0 entry in CHANGES
    With the flip only: ``2.0.0 <date>`` at the top of ``CHANGES`` (``--date``, by default
    the day of the plan), with the renames and removals, the fields of
    ``template_description.json`` that changed, the licenses and atlases, the files written
    by hand over files of the template (``Rewritten``), and the new files. Older entries
    stay; a template without CHANGES gets one.

Findings
--------

A blocking finding stops the plan: ``tfmgr migrate plan`` exits with 1, and ``apply``
refuses the plan. The others are notes in ``plan.md``.

``M101`` A new name breaks the naming rules (blocks)
    No rule or decision covers it. ``plan.md`` gives a ``renames`` decision to complete.

``M102`` A rule would set an entity the name already has (blocks)
    Write a ``renames`` decision for the file.

``M103`` Two files would take the same name (blocks)
    A ``renames`` decision renames or removes one of them.

``M104`` Two names would differ only in letter case (blocks)
    As M103: some file systems would hold only one of them.

``M105`` A new name is an old name of the renames table (blocks)
    The template action forbids it: give the file another name.

``M106`` A file would move to a name the legacy skeleton leaves out (blocks)
    Names under ``docs/``, the atlases and cohorts tables, and the atlas descriptions are
    for TemplateFlow 2.0 clients only.

``M107`` A file would move to another directory (blocks)
    Renames stay in their directory.

``M108`` A decision of the config is stale (blocks)
    It matches no file, or not as many as its ``count`` says: the template changed, so
    review and update the decision.

``M109`` The ``res`` key of a file is ambiguous (blocks)
    Its grid matches several blocks, or no grid is shared by most files of a key. Settle
    it in ``res_assign``.

``M110`` Facts about a file are missing (blocks)
    Its header facts or label values are not shipped: read them (step 1) and pass them with
    ``--headers`` or ``--labels``.

``M111`` Facts about a file are stale (blocks)
    The file changed since its facts were read (their md5 differs): read them again.

``M112`` A GIFTI file does not fit the rule that renames it (blocks)
    For R13, the file is not a mesh. Write a ``renames`` decision for it.

``M113`` A decision of the config also matches a new name (blocks)
    It would apply again to a migrated template: narrow its ``match`` so that it matches
    old names only.

``M114`` A sidecar applies to files that take different suffixes (blocks)
    For R10, a ``stat-<x>`` sidecar applies to a volume, which becomes a ``statmap``, and to
    a table or a label GIFTI, which keeps ``dseg``: one name cannot serve both. Write a
    ``renames`` decision for the sidecar, or split it.

``M201`` README.md is missing
    Write it by hand (T10, ``--authored``). Until then the template cannot move to 2.0.

``M202`` A segmentation has no lookup table
    Add a ``tables.sources`` entry that cites its upstream table.

``M203`` A template, atlas or sidecar has no license in the config
    Its ``License`` stays as it is. Add a ``licenses.table`` entry.

``M204`` A generated file cannot be computed (blocks)
    The metadata it is generated from cannot be read: fix them (``edits``, or in the
    template).

``M205`` The result is not strict-clean
    The versions and CHANGES stay as they are (`When a template moves to 2.0`_);
    ``plan.md`` lists the errors that remain.

``M206`` A lookup table does not describe its image (blocks)
    Label values without a row, or a 4D probabilistic segmentation whose rows are not its
    volumes 1 to N. Correct the table through ``tables.layouts`` or ``tables.sources``.

``M207`` Rows of a lookup table label no voxel or vertex
    Of the images the table describes.

``M208`` The values of a segmentation are not integers, or carry a scale factor
    Values off integers by a scale factor are rounded before the check of the table;
    other values skip it. The data may need a fix upstream.

``M209`` A lookup table cannot convert (blocks)
    It matches no layout of the config, or several, or its conversion fails. ``plan.md``
    gives a ``tables.layouts`` entry to complete when no layout matches.

``M210`` The GIFTI files of a surface atlas disagree on its label table
    The table comes from the file the layout prefers (``prefer``), and the note names the
    others.

``M211`` A license text is needed but missing (blocks)
    Neither tfmanager nor the config has it: add it to ``licenses.texts``, with its source.

``M212`` An atlas has no row in the config
    The atlases table leaves it out, and its sidecars stay as they are. Add an ``atlases``
    row.

``M301`` A name that released clients know would vanish from the legacy skeleton (blocks)
    The superdataset builds the legacy skeleton from the templates and their
    ``.renames.tsv``, and stops when a name of the previous legacy skeleton would vanish.
    Every plan simulates that build, with the rule of
    `templateflow/templateflow#219 <https://github.com/templateflow/templateflow/pull/219>`__
    for files merged into another (R22). Without ``--legacy-skeleton``, the gate checks
    every name the legacy skeleton may list: the template's files and the old paths of its
    rows.
