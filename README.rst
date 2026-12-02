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

Adding a template needs DataLad and the TemplateFlow client: ``pip install tfmanager[add]``.
