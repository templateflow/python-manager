Unreleased
==========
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