"""Parse and write TemplateFlow file names.

A TemplateFlow file name is a BIDS-like name in which the ``tpl`` entity replaces ``sub``:
``tpl-<label>[_<key>-<value>]*_<suffix><extension>``. Paths are relative to the template
directory (``tpl-<label>/``) and use POSIX separators.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: Extensions made of several dot-separated parts, longest first
COMPOUND_EXTENSIONS = (
    '.dlabel.nii',
    '.dscalar.nii',
    '.dtseries.nii',
    '.label.gii',
    '.shape.gii',
    '.func.gii',
    '.surf.gii',
    '.nii.gz',
    '.tsv.gz',
)
VOLUME_EXTENSIONS = ('.nii.gz', '.nii')
MESH_EXTENSIONS = ('.surf.gii',)
MESH_DATA_EXTENSIONS = ('.shape.gii', '.func.gii', '.label.gii', '.gii')


def split_extension(name: str) -> tuple[str, str]:
    """Split a file name into stem and extension.

    >>> split_extension('tpl-X_res-1_T1w.nii.gz')
    ('tpl-X_res-1_T1w', '.nii.gz')
    >>> split_extension('tpl-X_hemi-L_den-32k_dseg.label.gii')
    ('tpl-X_hemi-L_den-32k_dseg', '.label.gii')
    >>> split_extension('LICENSE')
    ('LICENSE', '')
    """
    for ext in COMPOUND_EXTENSIONS:
        if name.endswith(ext) and len(name) > len(ext):
            return name[: -len(ext)], ext
    stem, dot, ext = name.rpartition('.')
    if not dot or not stem:
        return name, ''
    return stem, f'.{ext}'


@dataclass(frozen=True)
class FileName:
    """A parsed file name."""

    path: str
    """Path relative to the template directory (POSIX separators)."""
    entities: dict[str, str] = field(default_factory=dict)
    """Entities in order of appearance, keyed as in file names (``res``, ``den``...)."""
    suffix: str | None = None
    extension: str = ''
    malformed: tuple[str, ...] = ()
    """Tokens that are neither ``key-value`` pairs nor the final suffix."""
    duplicates: tuple[str, ...] = ()
    """Entity keys that appear more than once (the last value wins in ``entities``)."""

    @property
    def basename(self) -> str:
        return self.path.rsplit('/', 1)[-1]

    @property
    def dirname(self) -> str:
        return self.path.rpartition('/')[0]

    @property
    def is_bids(self) -> bool:
        """Whether the name starts with a ``tpl-`` entity."""
        return 'tpl' in self.entities

    @property
    def kind(self) -> str:
        """Coarse file type: volume, mesh, meshdata, xfm, table, json, text or other."""
        if self.suffix == 'xfm':
            return 'xfm'
        if self.extension in VOLUME_EXTENSIONS:
            return 'volume'
        if self.extension in MESH_EXTENSIONS:
            return 'mesh'
        if self.extension in MESH_DATA_EXTENSIONS:
            return 'meshdata'
        if self.extension == '.tsv':
            return 'table'
        if self.extension == '.json':
            return 'json'
        if self.extension in ('.md', '.txt', '.rst') or self.basename in (
            'LICENSE',
            'CHANGES',
            'README',
        ):
            return 'text'
        return 'other'

    def with_entities(self, entities: dict[str, str], suffix: str | None = None) -> FileName:
        """Return a copy with other entities (and optionally another suffix)."""
        return FileName(
            path=self.path,
            entities=dict(entities),
            suffix=self.suffix if suffix is None else suffix,
            extension=self.extension,
        )


def parse(path: str) -> FileName:
    """Parse a path relative to the template directory.

    >>> f = parse('tpl-MNI152NLin2009cAsym_res-01_desc-brain_T1w.nii.gz')
    >>> f.entities, f.suffix, f.extension
    ({'tpl': 'MNI152NLin2009cAsym', 'res': '01', 'desc': 'brain'}, 'T1w', '.nii.gz')
    >>> parse('cohort-1/tpl-MNIInfant_cohort-1_res-1_T1w.nii.gz').entities['cohort']
    '1'
    >>> f = parse('tpl-NMT31Sym_atlas-CHARM_label-ACC_scale-3_desc-k3.label.gii')
    >>> f.suffix is None, f.entities['desc']
    (True, 'k3')
    >>> parse('template_description.json').is_bids
    False
    >>> parse('tpl-X_res-1_res-2_T1w.nii.gz').duplicates
    ('res',)
    """
    path = path.replace('\\', '/').removeprefix('./')
    name = path.rsplit('/', 1)[-1]
    stem, extension = split_extension(name)
    if not stem.startswith('tpl-'):
        return FileName(path=path, extension=extension)

    tokens = stem.split('_')
    entities: dict[str, str] = {}
    duplicates: list[str] = []
    malformed: list[str] = []
    suffix = None
    for i, token in enumerate(tokens):
        key, dash, value = token.partition('-')
        if dash and key and value:
            if key in entities:
                duplicates.append(key)
            entities[key] = value
        elif not dash and i == len(tokens) - 1 and token:
            suffix = token
        else:
            malformed.append(token)
    return FileName(
        path=path,
        entities=entities,
        suffix=suffix,
        extension=extension,
        malformed=tuple(malformed),
        duplicates=tuple(duplicates),
    )


def serialize(f: FileName, order: list[str]) -> str:
    """Write the base name of ``f`` with its entities in ``order``.

    Entities not in ``order`` keep their relative position, after the known ones.

    >>> order = ['tpl', 'cohort', 'atlas', 'seg', 'scale', 'res', 'den', 'label', 'desc']
    >>> serialize(parse('tpl-X_res-01_atlas-Y_desc-Z_dseg.nii.gz'), order)
    'tpl-X_atlas-Y_res-01_desc-Z_dseg.nii.gz'
    """
    rank = {key: i for i, key in enumerate(order)}
    keys = sorted(f.entities, key=lambda k: (rank.get(k, len(rank)), list(f.entities).index(k)))
    parts = [f'{k}-{f.entities[k]}' for k in keys]
    if f.suffix:
        parts.append(f.suffix)
    return '_'.join(parts) + f.extension
