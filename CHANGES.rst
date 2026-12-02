Unreleased
==========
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