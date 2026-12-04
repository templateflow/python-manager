"""Migration of the Archive's templates to TemplateFlow 2.0 (``tfmgr migrate``).

A template is read into a :class:`~tfmanager.migrate.snapshot.Snapshot` (from the skeleton
zip of the Python client, or from a checkout), and the migration is planned from the
snapshot, the approved decisions (``config/``) and the facts of image headers (``data/``),
without image data. The plan is then applied to a checkout as git commits, which are
never pushed.
"""
