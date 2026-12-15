26.0.0rc17 (December 15, 2026)
==============================
TF508 (a software license on image data) is a warning, so MNI152Lin can migrate, and the pull
request that ``tfmgr add`` opens gives the address of the template's preview.

* The pull request that ``tfmgr add`` opens gives the address of the template's preview
  (https://www.templateflow.org/intake-previews/templates/<ID>/), and says that previews are
  built once a day and go online after a maintainer approves the upload; ``tfmgr add``
  prints the address too.
* TF508 (a software license on image data) is a warning in strict mode too, and covers MIT,
  BSD, Apache, MPL, ISC, 0BSD, Zlib, EPL, Artistic, BSL-1.0 and EUPL licenses besides GPL, LGPL
  and AGPL. ``tfmgr add`` no longer refuses such a template: its strict validation reports the
  warning. MNI152Lin's SPM12 templates (GPL-2.0-or-later) no longer keep it at TemplateFlow
  1.x; Schaefer2018 (MIT, in MNI152NLin6Asym, MNI152NLin2009cAsym and fsaverage) gets the
  warning.

26.0.0rc16 (December 14, 2026)
==============================
The Markdown report of ``tfmgr validate`` links each rule to its description on the website.

* The Markdown report of ``tfmgr validate`` (``--format markdown``) links each rule to
  https://www.templateflow.org/contributing/validation/, where the website serves its
  description: the former ``/docs/contributing/validation/`` address does not exist.

26.0.0rc15 (December 12, 2026)
==============================
TemplateFlow URIs (``tf:``) with the Archive's shared atlas pages and license texts, the
metadata of the last three templates to migrate (MNI152NLin6Asym, MNI152NLin2009cAsym,
fsaverage), and no ``res`` key for files the config removes.

* TemplateFlow URIs: ``tf::<path>`` names a file of the Archive by its path from the Archive's
  root, ``tf:<label>:<path>`` a file of a template, as BIDS URIs do for datasets. New checks:
  TF342 (error; warning for templates that predate 2.0), a malformed URI in a template's
  Markdown pages or ``LICENSE``; and, on the Archive, TF807 (error; warning while the Archive
  predates 2.0), a URI that names no file, and TF808 (warning), a page of the Archive's
  ``docs/atlases/`` that describes an atlas fewer than two templates hold, or that no template
  page points to. An atlas that two or more templates hold is described once, in the Archive.
* The Archive holds the texts of the licenses of the SPDX License List whose text names no
  copyright holder (CC-BY-4.0, CC-BY-SA-4.0, CC0-1.0, GPL-2.0-or-later and the like), in its
  own ``docs/licenses/``; a template holds the texts of its ``LicenseRef-`` licenses and of
  licenses that name their holder (MIT, BSD-3-Clause and the like). TF506 asks for those only,
  TF507 warns about a template's copy of a text the Archive holds, and the Archive gets TF805
  (error; warning while it predates 2.0), a text it lacks, and TF806 (warning), a text no
  template uses or that belongs to a template. T07 writes only the texts a template holds.
* Files that a decision of the config removes take no ``res`` key. Their grids made new blocks
  that no file used once they were gone (TF330): the two head masks that MNI152NLin2009cAsym
  removes would have left blocks 5 and 7. A key that only removed files name is not reserved
  either, so a new grid can take it.
* MNI152NLin6Asym metadata: the transform named from MNI152NLin2009cAsym (h5 and .mat; it maps
  the other way) and the five DiFuMo images with their tables are removed (rows ``n/a``); the
  RRID (FSL's, the software) goes; the Harvard-Oxford tables give FSL's reference points as
  voxels of the RAS ``res-2`` grid (``i = 90 - x``), described as points inside the label, not
  centroids; the reason of the HOSPA probseg table names the scaling its images had; the HOCPAL
  table keeps FSL's names and points over the one templateflow/tpl-MNI152NLin6Asym#11 merged.
* MNI152NLin2009cAsym metadata: the OASISTRT20 affine and the two head masks are removed (rows
  ``n/a``), so DiFuMo's own grids take keys 5 and 6; the MASSP20 row names the MASSP 2.0
  younger atlas (doi 10.21942/uva.27291963.v2), which the image equals; the carpet segmentation
  takes Harvard-Oxford's CC-BY-SA-4.0 in a sidecar, and its table's ``xyz`` is the rounded centre
  of mass; the boldref sidecar calls the registration affine; ``ReferencesAndLinks`` drop
  ANIMAL+INSECT.
* fsaverage metadata: the FreeSurfer colour table ``seg-aparc_dseg.tsv`` (no image uses it) is
  removed; fsaverage6's average T1 becomes ``res-1_desc-fsaverage6_T1w``; Lausanne2018 takes the
  authors and description of its sidecar (Yasser Aleman-Gomez's symmetric version, CC BY 4.0 as
  TemplateFlow's assertion); the license notes and the table layout say which FreeSurfer files
  give each colour, and the reason of the ``desc-std`` spheres names HCPpipelines'
  ``fsaverage_std_sphere`` files.
* Big three, after the review of their atlas pages: MNI152NLin6Asym's dilated brain mask (FSL's
  ``MNI152_T1_2mm_brain_mask_dil``) leaves ``atlas-HCP`` and becomes ``res-2_desc-dilBrain_mask``,
  under the template's license; the Lausanne2018 row names the Connectome Mapper's symmetric
  version (CMTKLIB-data v1.1) with the medial wall of Desikan2006 ``desc-curated``; the
  Provenance of fsaverage's FreeSurfer atlases names only the FreeSurfer subjects of the
  densities the template holds (no ``fsaverage3``); fsaverage's Schaefer2018 sidecar loses its
  em dash; the Schaefer2018 rows link CBIG's repository at commit 634f676; the reason of the
  MNI152NLin2009cAsym Harvard-Oxford tables gives the measured centroid distances per threshold.
* Big three, after the claim check of their READMEs and atlas pages: fsaverage's Schaefer2018 row
  also cites Kong et al. (2021), the paper of the ``seg-kong17n`` files; the reasons of the
  Harvard-Oxford tables call FSL's ``xyz`` reference points, not centres of gravity; the notes on
  the lateralized atlas name the Harvard-Oxford archive on NITRC instead of FSL 5, whose
  ``data_atlases`` tags hold no lateralized file.

26.0.0rc14 (December 11, 2026)
==============================
The batch-5 metadata (dhcpAsym, dhcpVol, fsLR), a warning for label GIFTI files whose labels
are not stored as INT32 (TF716), and 2.0.0 CHANGES entries that name every field the config's
edits correct.

* New warning TF716 (``label-gifti-type``; info for templates that predate 2.0): a GIFTI label
  file (``.label.gii``) has a DataArray that is not stored as labels of type
  ``NIFTI_TYPE_INT32`` with Intent ``NIFTI_INTENT_LABEL``, which the GIFTI 1.0 format sets for
  label files (section 13.3). ``--level content`` reads the attributes from the XML. In the
  Archive it flags fsLR's six medial-wall masks (float32 metrics, which its migration
  re-encodes), onavg's six cortex masks and SUIT's three flat-map atlases (uint8;
  templateflow/tpl-onavg#5 and templateflow/tpl-SUIT#5 re-encode them).
* Batch-5 metadata: dhcpAsym's ``Authors`` spell Teixeira RPAG as Crossref does, and the
  sidecars of its two week-42 ``space-fsaverage`` spheres say they come from NiBabies (the
  same bytes as its M-CRIB-S registration spheres) and name NiBabies' six authors, who release
  them under CC BY 4.0, as the rest of the template; dhcpVol's lookup-table layout is named for
  IRTK, whose segment tables they are (``dhcpVol-IRTK``, was ``dhcpVol-ITK-SNAP``); fsLR's
  ``ReferencesAndLinks`` name HCPpipelines' ``standard_mesh_atlases`` at commit ec72955 instead
  of its master branch, and the reason of its license entry calls the ``space-fsaverage``
  spheres Workbench output on the fs_LR mesh.
* The 2.0.0 ``CHANGES`` entry names every field that the config's edits correct in a file. When
  two edits changed the same file, it named only the fields of the last one: the entries of
  MNIInfant, MNIPediatricAsym, NKI, NMT31Sym, OASIS30ANTs, PNC, RESILIENT and UNCInfant each
  left out fields of their ``template_description.json`` (their templates correct the line).

26.0.0rc13 (December 10, 2026)
==============================
The second round of batch-4 metadata, from the review of its READMEs: authors, funding, atlas
descriptions, WHS's T2starw, UNCInfant's removed intensity maps and MouseIn's two CCFv3 groupings.

* Batch-4 metadata, second round: NMT31Sym's two grants are both NIMH's (``Funding`` paired
  ZICMH002888 with NINDS), its D99 row tells how Jung et al. (2021) brought the atlas to the
  NMT v2, and its SARM row no longer dates Paxinos et al.; NKI's and OASIS30ANTs's ``Authors``
  are Avants BB and Tustison NJ, whom their figshare record credits, and PNC's spell Sleiman
  PMA as Crossref does; WHS's T2*-weighted images become ``T2starw`` (BIDS 1.11 replaces
  ``T2star``), as VALiDATe29's, and the sidecars of its ``atlas-Osen2019`` brain masks name
  all the structures they leave out; UNCInfant's three ``label-cerebrum_probseg`` (rescaled
  intensities, not probabilities) are removed; MouseIn's CCFv3 regions become ``seg-v1``, next
  to the authors' second grouping (``seg-v2``, which the template adds itself), and label 39
  of its table is spelled "commissure".

26.0.0rc12 (December 9, 2026)
=============================
The participants tables of the migration config, which 26.0.0rc11 left out of the package:
with rc11, ``tfmgr migrate plan`` stopped on loading the config.

* The package ships the participants tables of the migration config
  (``migrate/config/participants/``). 26.0.0rc11 left them out, so ``tfmgr migrate plan``
  stopped on loading the config of an installed rc11 ("participants PNC: no file
  participants/tpl-PNC_sample.tsv"). A test checks that ``package_data`` covers every data
  file of the package.

26.0.0rc11 (December 9, 2026)
=============================
How segmentations and masks are stored (TF715), markdown pages of a template's own under
``docs/``, and the metadata of NKI, OASIS30ANTs, NMT31Sym, PNC, UNCInfant and WHS: for the
fourth batch of migrations.

* ``docs/`` may hold markdown pages of its own (``docs/<name>.md``), such as the authors'
  README of a template, which a TemplateFlow README replaces: TF203 no longer reports them.
* New warning TF715 (``label-storage``): a discrete segmentation (``dseg``) not stored as
  int16, or a mask not stored as uint8, without scaling (``scl_slope`` 0, 1 or NaN and
  ``scl_inter`` 0). ``tfmgr sanitize --fix`` stores the labels in that type when they are whole
  numbers it holds; scaled labels that read off whole numbers (uint8 with ``scl_slope``
  207/255, as NKI's were) are rounded only with ``--fix-unsafe``. TF709 checks anatomical images
  only: it no longer narrows labels to the smallest unsigned type, which would undo int16
  segmentations.
* A ``renames`` entry of the migration config may remove one file by its old path
  (``path``), also a file with no BIDS name; a ``participants`` entry may give a template
  that has no table one from a cited upstream list (``file``, under
  ``migrate/config/participants/``).
* Batch-4 metadata: NKI's ``template_sample.tsv`` (the 13 children of ANTs' NKI10andUnder
  template) is removed, its malf table notes the 65 labels without voxels, and its
  references add Tustison et al. 2014; OASIS30ANTs names MICCAI 2012; NMT31Sym's tissue 5
  is arterial blood vasculature; PNC gets a participants table (120 identifiers from
  PennBBL, ages and sexes n/a) and two references; UNCInfant's neonatal images are T2w,
  cohorts 2 and 3 have their sample, the version is 2.6 and the average segmentation is
  described anew; WHS's ``atlas-v3`` brain masks become ``desc-v2brain`` and
  ``atlas-Osen2019_desc-brain``, and its three brain masks get sidecars.

26.0.0rc10 (December 9, 2026)
=============================
Maps of a statistic (``stat``, ``statmap``), cohort ages that say what they count from
(``age_reference``), and the metadata of MNIPediatricAsym, RESILIENT, VALiDATe29, SUIT and
Fischer344: for the third batch of migrations.

* New entity ``stat`` and new suffix ``statmap``, for maps of a statistic. Neither is in BIDS
  1.11: TemplateFlow takes them from the BIDS statistical model derivatives draft (BEP041),
  as nilearn writes them (``stat-<label>_statmap``). ``stat`` goes just before ``desc``.
* R10: a ``dseg`` volume with ``stat-<x>`` becomes a ``statmap`` (it kept ``dseg`` and moved
  ``stat`` to ``desc``); tables and label GIFTIs keep ``dseg``. A JSON sidecar follows the
  files it applies to (BIDS inheritance): it keeps ``dseg`` when they are tables or label
  GIFTIs only, and a sidecar that applies to both kinds blocks the plan (new finding
  ``M114``). SUIT's two Buckner2011 confidence maps hold silhouette values, not labels:
  ``seg-7n_res-1_stat-confidence_statmap`` and ``seg-17n_...``, each with a sidecar that
  says so. Clients that do not know ``stat`` no longer return them with the dseg.
* R12: a volume without ``res`` in a cohort that has no file named with a new key joins
  that key when its grid differs from the other cohorts' only in the origin, as cohorts
  share a new key. RESILIENT's T1 maps (cohorts 1 to 3) name ``res-1``; without this, its
  cohort-4 files took a ``res-2`` of their own.
* Cohort ages say what they count from: a cohort's new ``age_reference`` is ``postnatal``
  (birth, the default) or ``postmenstrual`` (the first day of the mother's last menstrual
  period), and the cohorts table has an ``age_reference`` column. The same unit carried both:
  UNCInfant's and the dHCP templates' weeks are postmenstrual, RESILIENT's are postnatal. The
  cohorts sidecar describes ``weeks`` as weeks; it said gestational weeks of neonates.
* Config: the cohorts of UNCInfant, dhcpVol, dhcpAsym and dhcpSym have
  ``age_reference: postmenstrual``.
* Config: VALiDATe29's ``desc-brain_T2w`` becomes ``desc-brain_T2starw`` (the authors'
  T2\*-weighted template), and SUIT's ``sulc.shape.gii`` becomes ``curv.shape.gii`` (its data
  are mean curvature, by its own metadata).
* Config: MNIPediatricAsym drops ANIMAL+INSECT from ``ReferencesAndLinks``, and its cohort 4
  is "pre- to mid-puberty". RESILIENT's cohorts give no sample size for cohorts 3 and 4
  (the sources disagree) and sex ``M``; its tissue sidecars cite MacNicol et al. (2022) and
  say that only forebrain and midbrain regions are labeled. Fischer344 cites the Zenodo
  concept record and version v4, and its atlas row names both of its curators. The
  VALiDATe29 atlas row says where its labels come from (three ex vivo brains).
* Config: tpl-WHS's ``res-2`` tissue sidecar no longer calls the image RESILIENT's: it
  labels the cerebellum and the hindbrain too. RESILIENT's tissue sidecars say "Tissue
  labels", and each SUIT confidence sidecar names its parcellation (7 or 17 networks).
* Config: the Buckner2011 and Diedrichsen2009 rows (SUIT, MNI152NLin6Asym) correct two slips
  of the lab's descriptions: "each cerebellar voxel with" (was "voxel and with"), and the
  "MRI atlas" of Schmahmann et al. 2000 (was "fMRI atlas").

26.0.0rc9 (December 8, 2026)
============================
Names that scripts build at run time from old names, and the metadata of the NIHPD and ICBM
2009a/b templates: for the second batch of migrations.

* The files of ``scripts/`` in ``plan.md`` and ``pr.md`` also list names with placeholders
  (``{...}``, ``%s``, ``$var``, ``*``) that match old names and not their new names, as
  when a script builds ``desc-{out_desc}_dseg.tsv``, and pieces of old names that no new
  name has (``atlas-v3``, ``dparc``), with what the renames make of them (``plan.json``:
  ``kind`` and ``names`` of each such mention). Names written in full are listed as before.
* Config: MNIInfant's ``Authors`` are those of the paper the MNI asks users to cite
  (Fonov et al. 2009).
* Config: the ``RRID`` of MNIInfant and of MNIPediatricAsym was SciCrunch's record of the
  ICBM 2009 atlases. They become the records of the NIHPD atlases: ``RRID:SCR_008795``
  (Objective 2, birth to 4.5 years) and ``RRID:SCR_008794`` (Objective 1, 4.5 to 18.5 years).
* Config: MNI152NLin2009aAsym, MNI152NLin2009bAsym and MNI152NLin2009bSym drop ANIMAL+INSECT
  (Collins et al. 1999) from ``ReferencesAndLinks``: it is the reference of the lobe atlas,
  which the MNI's packages of these templates do not include.

26.0.0rc8 (December 7, 2026)
============================
Checks for damaged images (TF712 to TF714), the files written by hand in the 2.0.0 entry of
CHANGES, and MNI152NLin6Sym's links: for the first templates after the pilot.

* The 2.0.0 entry of CHANGES lists the files written by hand over files of the template
  (``Rewritten: README.md.``); it listed only new files.
* Config: MNI152NLin6Sym's ``ReferencesAndLinks`` point to the MNI page of the template
  instead of FSL's former wiki page, which now redirects to FSL's documentation of its own,
  asymmetric template.
* New checks of image content, each the mark of values lost when an image was written.
  An error, TF712 (``constant-image``): every voxel stores the same value, so the image
  holds no data and ``tfmgr add`` refuses it, as it does an unreadable one (TF711). Two
  warnings: TF713 (``type-limits``), voxels of an unscaled integer image at the limits of
  its type, where values that overflowed wrap and missing values (NaN) cast to an integer
  land; TF714 (``few-levels``), an anatomical image with fewer than 128 distinct values, or
  fewer than 300 spread over a range of at least twice their number, as when values are
  truncated to whole numbers. Images of the Archive with these defects passed
  ``tfmgr validate`` until now.

26.0.0rc7 (December 7, 2026)
============================
The scripts of migrated templates in the migration plan, a check of the keys of sidecars,
and a ``tfmgr validate`` that refuses a path without templates.

* ``plan.md`` and ``pr.md`` list the files of ``scripts/``, which the migration leaves as
  they are, with the names of renamed or removed files that they contain as literal text,
  and the new names (``plan.json``: ``scripts``).
* The config's license notes for CerebrA and dhcpVol name the authors' GIN repositories.
* New check TF321 (``entity-key``): a key of a JSON sidecar that is an entity (``hemi``,
  ``label``, ...) is an error in TemplateFlow 2.0 and a warning before. The client
  indexes it as metadata of every file the sidecar applies to, so queries that set that
  entity to ``None`` miss them.
* The lookup tables of CerebrA (MNI152NLin2009cSym) and Goerzen2020 (Fischer344) name
  their hemisphere column ``hemisphere``, not ``hemi``.
* ``tfmgr validate`` refuses a path that holds no template, with exit code 2: a template
  directory must be named ``tpl-<label>``. Such a path (a worktree under another name)
  passed with 0 errors, unchecked.

26.0.0rc6 (December 6, 2026)
============================
Pages for atlases in migrated templates.

* The atlases table of a migrated template (T04) points to the page of each atlas that has
  one: ``readme`` is ``docs/atlases/<label>.md`` when the template has that file, or when
  it is written by hand (``tfmgr migrate plan --authored``).
* New warning TF609 (orphan-atlas-page): a page in ``docs/atlases/`` that is the
  ``readme`` of no atlas in the atlases table.

26.0.0rc5 (December 5, 2026)
============================
The tools of the migration to TemplateFlow 2.0: ``tfmgr migrate`` plans and applies it,
template by template, and ``tfmgr generate`` writes the generated files.

* Python 3.13 or newer, following `SPEC 0 <https://scientific-python.org/specs/spec-0000/>`__
  (tested on 3.13 to 3.15).
* New command ``tfmgr generate atlases|cohorts|templates|dataset|all [--check] [PATH]``
  writes the files generated from metadata: the atlas descriptions and the cohorts table
  of a template, and templates.tsv and dataset_description.json at the root of the
  Archive. dataset_description.json follows BIDS 1.11 (``DatasetType: derivative``,
  ``License: LicenseRef-TemplateFlow-PerTemplate``), and its ``TemplateFlowVersion``
  becomes 2.0.0 once every template is at 2.0.0. ``--check`` changes nothing and exits
  with 1 when there are files to write.
* ``tfmgr add`` writes the generated files of the template before validating it.
* New command ``tfmgr migrate headers ARCHIVE [--needs] [-o TSV]`` reads, with nibabel, the
  facts of image headers that the migration to TemplateFlow 2.0 needs (the grid of every
  volume, volumes of 4D probabilistic segmentations, GIFTI intents), from an
  Archive checkout whose image data are present (``--needs`` lists the files to fetch).
  The table is keyed by md5, so migration plans need no image data; the facts of the
  Archive are shipped with tfmanager (``migrate/data/headers-2.0.0.tsv``). Snapshots of
  templates, from the v2 skeleton zip or from a checkout, have the same fingerprint.
* The new names of the migration to TemplateFlow 2.0: ``tfmanager.migrate.names`` renames
  the files of a template (rules R01 to R22, then R99) from its snapshot, the header facts
  and the decisions of ``migrate/config/2.0.0.yaml`` (atlas labels, renames of single
  templates, ``res`` keys). Every volume takes the ``res`` key of its grid: blocks that no
  file matches are rebuilt from their files, and volumes off their block take a new key.
  Findings M101 to M113 block a plan (uncovered names come with a decision to fill in),
  and ``migrate.renames`` merges and checks a template's ``.renames.tsv`` as the template
  action reads it. A probabilistic segmentation of one volume names its class with
  ``label`` (R21), and a file renamed onto a copy with the same bytes merges into it
  (R22). A test pins the renames of the Archive (``tests/data/renames-2.0.0.tsv``).
* The content of the migration to TemplateFlow 2.0: ``tfmanager.migrate.content`` updates
  the files of a template after its renames. References to renamed files follow them in
  JSON files (T05); template_description.json takes ``res`` blocks that fit its files'
  headers, ``RRID:`` prefixes, ``Funding`` as a list and cohort ages as ``[min, max]``
  (T06); files written by hand (T10), the generated files (T08) and ``.gitattributes``
  (T09) are written; and, only when the result passes the validator in strict mode, the
  versions change and CHANGES gets a 2.0.0 entry (T11). ``migrate.engine.plan_template``
  joins names and content: a renamed file whose bytes change gets an ``n/a`` row, so its
  old name keeps its old bytes. The config's ``edits`` correct fields of JSON files. A test
  pins the ``res`` blocks of the migrated Archive (``tests/data/res-2.0.0.tsv``).
* The tables of the migration to TemplateFlow 2.0 (``tfmanager.migrate.lookups``): lookup
  tables take the BIDS columns ``index``, ``name``, ``abbreviation``, ``color`` (``#rrggbb``)
  and ``mapping``, in UTF-8 with tabs and ``n/a``, rows sorted by index (T01). The config's
  ``tables.layouts`` say how each other layout converts and describe the columns it keeps
  in the table's JSON sidecar; the fsaverage tables are rebuilt from the label tables of
  their GIFTI files. ``tables.sources`` writes tables from cited upstream files (T02), and
  ``participants`` converts participants tables to ``participant_id`` (``sub-`` and the
  letters and digits of the original, kept in ``source_id``), merging the rows of a
  participant imaged more than once (T03). Descriptions of columns no table has are
  removed.
* Every lookup table is checked against its images: label values without a row (M206) and,
  for 4D probabilistic segmentations, rows that are not the volumes 1 to N block a plan;
  segmentations without a table (M202), rows that label nothing (M207) and values stored
  as non-integers (M208) are notes. New command ``tfmgr migrate labels ARCHIVE [--needs]
  -o DIR`` reads the label values of every segmentation, and the label tables of GIFTI
  files, into two tables keyed by md5, shipped with tfmanager
  (``migrate/data/labels-2.0.0.tsv``, ``labeltables-2.0.0.tsv``).
* The 54 segmentations of the Archive without a lookup table get one, and the
  MNI152NLin6Asym Harvard-Oxford tables are rebuilt: 24 tables under
  ``migrate/config/tables/``, each written from a cited upstream file (FSL, FreeSurfer,
  HCP Pipelines, Mindboggle, the authors of MouseIn, the UNC infant atlases and the
  Waxholm Space atlas, with their sha256) or, for the order of 4D probabilistic
  segmentations and for tissue maps, from the data and the papers. A table a source
  replaces is no longer converted first, and planning a migrated template writes it no
  more. WHS's ``res-2`` ``atlas-v3`` image, a tissue map, becomes ``desc-tissues``.
  Closes templateflow/templateflow#203.
* The licenses of the migration to TemplateFlow 2.0 (``tfmanager.migrate.licensing``, T07):
  the config's ``licenses.table`` gives the license of each template of the Archive, of
  each atlas and of three subsets of files, citing its upstream statement (URL, a verbatim
  quote, the evidence saved on 2026-12-05), or saying that there is none and TemplateFlow's
  assertion stands. template_description.json takes the SPDX ``License``; LICENSE starts
  with its ``SPDX-License-Identifier`` line, and the six missing LICENSE files are written
  from the license texts; the ``License`` of JSON sidecars and the ``license`` of rows of
  the atlases table follow their atlas or files; and ``docs/licenses/`` gets the text of
  each other license in use. Texts that tfmanager does not bundle are under
  ``migrate/config/licenses/``, each cited with its URL and sha256. A template or sidecar
  without an entry keeps its License (M203); a license
  without a text blocks a plan (M211). CHANGES entries say what changed in the licenses.
* The atlases of the migration to TemplateFlow 2.0 (``tfmanager.migrate.atlases``, T04):
  the config's ``atlases`` gives a row of ``tpl-<label>_atlases.tsv`` for each of the 35
  atlases of the Archive (name, description, authors, curators, references), each citing
  its sources, with the license of its ``licenses.table`` entry. The sidecars of an atlas
  in the table lose the fields of the atlas as a whole, which its generated
  ``atlas-<label>_description.json`` now holds. An atlas without a row keeps its sidecars
  (M212). template_description.json writes Authors and Curators as "Family I" (T06), and
  config ``edits`` may create a sidecar (``create: true``): the migration describes the
  ``desc`` and ``atlas`` values that renames drop, corrects authors, broken links and the
  ages of the dhcp surface templates (postmenstrual weeks).
* New commands ``tfmgr migrate plan``, ``apply`` and ``verify`` move templates to
  TemplateFlow 2.0. ``plan (-t tpl-<label> | --all) --source ZIP|DIR -o OUT`` writes, for
  each template, ``plan.json`` (what ``apply`` reads: fingerprints and manifests of the
  base and the result, the renames with their rules, the text and git blob of each file
  written, the findings, the validation it predicts and the two commit messages),
  ``plan.md`` (the complete plan, with diffs, for review), ``pr.md`` (the body of the
  template's pull request, within GitHub's limit) and ``renames.tsv``, and exits with 1
  when a plan is blocked. ``--headers`` and ``--labels`` add facts read later,
  ``--authored DIR`` adds files written by hand (``DIR/tpl-<label>/<path>``), and
  ``--config`` replaces the shipped config. ``apply PLAN DIR`` builds two commits with git
  plumbing, the file names and then the metadata (a commit that would change nothing is
  left out: a template planned again once its README is written gets one), checks them
  (fingerprints, annex keys, only planned paths changed, the validation predicted) and
  only then creates and checks out the branch ``migrate/2.0.0``. It refuses a blocked
  plan, a checkout that is not the plan's base (listing what differs), changes in the
  worktree, an existing branch, an ``adjusted/`` branch and unlocked annexed files; it
  rolls back on failure and never pushes. ``--dry-run`` builds the commits in a temporary
  object store. ``verify PLAN DIR [--ref REF]`` checks a commit, such as a rebased pull
  request, against the plan. A CI job runs these tests with git-annex.
* A plan simulates the legacy skeleton the superdataset builds (M301, blocking): every
  name that released clients know must stay, with the rule of
  templateflow/templateflow#219 for files merged into another. ``--legacy-skeleton ZIP``
  gives the exact names; without it, the gate checks every name the skeleton may list (the
  template's files and the old paths of its rows).
* New warning TF118 redundant-entity: a ``desc``, ``seg`` or ``label`` that tells its file
  apart from no other file of the template (``res``, ``den``, ``hemi`` and ``cohort``
  aside). Masks keep ``desc``, probabilistic segmentations keep ``label``, and
  ``desc-brain`` and the ``desc-tissues`` of tissue maps are always kept.
* ``probseg`` and ``midthickness`` take ``.shape.gii`` (probabilities and vertex areas on
  a surface).
* New internals for ``tfmgr generate`` and ``tfmgr migrate``: ``GitTree`` reads a template
  from a git commit without checking it out, ``collect_archive`` gathers what the
  Archive's files and checks need from its templates, and ``renames_problems`` checks a
  root renames table from its text. The checks report the same issues as before.
* New documentation page, *Migration to TemplateFlow 2.0*: what changes for the users of
  the Archive, how a template is migrated, the config, and every rename rule, content
  transform and finding of a plan, with examples from the Archive. A test keeps the page
  and the code in step.
* The documentation builds on Python 3.13 with tfmanager installed, and fails on
  warnings; ``docs/requirements.txt`` and the ``doc`` extra list only what the build uses.

26.0.0rc4 (December 3, 2026)
============================
TF804 follows the renames table the template action writes.

* TF804 renames-table reads the two columns of ``renames.tsv`` (``old_path``,
  ``new_path``), where ``new_path`` is the current path, ``n/a`` (removed, still served)
  or ``purge`` (removed from S3). It no longer requires a ``date`` column, which failed
  every row of the Archive's table. It checks the header, duplicates, paths outside the
  template, old paths that still exist, new paths that do not, and old paths pointing at
  other old paths.
* TF112 says whether a listed file was renamed, removed or purged.

26.0.0rc3 (December 3, 2026)
============================
Index values are not zero-padded.

* New rule TF117 zero-padded-index: ``res``, ``cohort``, ``scale`` and ``inv`` values
  are written without leading zeros (``res-1``, not ``res-01``), in file names and in
  the ``res`` and ``cohort`` keys of template_description.json. Issues on file names
  suggest the new name. Templates older than 2.0 get a warning.

26.0.0rc2 (December 2, 2026)
============================
``tfmgr sanitize`` becomes a linter, and ``tfmgr add`` stops changing data silently.

* ``tfmgr sanitize`` reports the image rules (TF701 to TF711) and fixes what it can:
  ``--check`` (the default) lists the problems, ``--fix`` applies the safe fixes (values
  and world coordinates kept), ``--fix-unsafe`` also those that rescale, round or move.
  The silent int16 cast, probseg rescaling and intensity normalization are gone (the
  latter for good), and the swapped ``--force-dtype``/``--deoblique`` options with them.
* New rules: TF707 not-ras, TF708 oblique, TF709 storage-dtype, TF710 image-units and
  TF711 unreadable-image. Issues say whether ``--fix`` or ``--fix-unsafe`` corrects them.
* ``tfmgr add`` copies the template without changing it, validates it strictly (images
  included) before uploading anything, and records each step in a work directory
  (``--workdir``, by default in the user cache directory), so a failed run resumes where
  it stopped. Failing commands stop it. It reconfigures existing GIN and GitHub
  siblings instead of replacing them, opens the pull request with ``gh`` (``hub`` is no
  longer needed), names the intake file ``tpl-<ID>.toml``, honours ``--nprocs``, asks
  for an SPDX license identifier, and writes the ``SPDX-License-Identifier`` header.

26.0.0rc1 (December 2, 2026)
============================
TemplateFlow 2.0 rule set and validator.

* New ``tfmgr validate`` checks templates (directories, Archive checkouts or skeleton zips)
  against the TemplateFlow 2.0 rule set: names in BIDS 1.11 order, layout, metadata,
  lookup tables, SPDX licenses, atlases and, with ``--level content``, image headers and
  values. Rules have stable codes (``TF101``...) and slugs; ``--mode legacy`` (the
  default for templates older than TemplateFlowVersion 2.0.0) reports naming problems
  as warnings. Output as text, JSON, GitHub annotations or Markdown.
* The rule set lives in ``tfmanager/schema/`` as YAML and JSON Schema, with a vendored
  copy of the BIDS 1.11.0 schema; the website renders its documentation from them.
* The core package no longer needs DataLad, nibabel or the TemplateFlow client: install
  ``tfmanager[add]`` to add templates, ``tfmanager[content]`` for image checks.

Farewell to OSF: OSF no longer accepts uploads, and the TemplateFlow submission
pipeline now stores the data of new templates on GIN (https://gin.g-node.org).

* ``tfmgr add`` creates a GIN sibling (``--gin-token`` / ``GIN_TOKEN``), publishes it
  as the dataset's common data source (``gin-src``), and pushes the data there before
  publishing the dataset on GitHub. The OSF options are gone.
* The OSF-only commands ``push``, ``get`` and ``geturls`` are removed, together with
  the ``datalad-osf`` and ``osfclient`` dependencies.
* ``pkg_resources`` (removed from recent setuptools) is replaced by ``importlib``.
* CI runs on pinned ``ubuntu-26.04`` runners with Python 3.10 to 3.12.

20.0.0a0 (April 24, 2020)
=========================
First Alpha release.