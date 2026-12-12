"""TemplateFlow URIs, written as BIDS URIs are (``bids:<dataset>:<path>``).

``tf::<path>`` names a file of the Archive itself, by its path from the Archive's root (such as
``tf::docs/atlases/Schaefer2018.md``); ``tf:<label>:<path>`` names a file of the template
``tpl-<label>``, by its path from the template's directory. The path is relative: no leading
slash, no ``..``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: A TemplateFlow URI in running text: the path ends at white space, a quote, a backtick or a
#: closing bracket; punctuation that ends a sentence is not part of it
URI = re.compile(r'(?<![0-9A-Za-z])tf:(?P<label>[0-9A-Za-z+]*):(?P<path>[^\s`\'"<>()\[\]]*)')
TRAILING = '.,;:!?'


@dataclass(frozen=True)
class TfUri:
    """A TemplateFlow URI: a template label (empty for the Archive) and a relative path."""

    label: str
    path: str

    def __str__(self) -> str:
        return f'tf:{self.label}:{self.path}'

    @property
    def archive_path(self) -> str:
        """The path of the file from the Archive's root.

        >>> TfUri('', 'docs/atlases/Schaefer2018.md').archive_path
        'docs/atlases/Schaefer2018.md'
        >>> TfUri('MNI152NLin6Asym', 'README.md').archive_path
        'tpl-MNI152NLin6Asym/README.md'
        """
        return f'tpl-{self.label}/{self.path}' if self.label else self.path

    def problem(self) -> str | None:
        """What makes the URI malformed, or ``None``.

        >>> TfUri('', 'docs/atlases/HOCPA.md').problem() is None
        True
        >>> TfUri('', '/docs/atlases/HOCPA.md').problem()
        'the path must be relative (no leading slash)'
        >>> TfUri('', 'docs/../README.md').problem()
        'the path must not contain ..'
        >>> TfUri('', '').problem()
        'no path'
        """
        if not self.path:
            return 'no path'
        if self.path.startswith('/'):
            return 'the path must be relative (no leading slash)'
        if '..' in self.path.split('/') or '\\' in self.path:
            return 'the path must not contain ..' if '\\' not in self.path else 'use / in paths'
        if '//' in self.path or self.path.endswith('/'):
            return 'the path must name a file'
        return None


def find(text: str) -> list[TfUri]:
    """The TemplateFlow URIs of a text, in order.

    >>> find('Described in `tf::docs/atlases/HOCPA.md`; see tf:fsLR:README.md.')
    [TfUri(label='', path='docs/atlases/HOCPA.md'), TfUri(label='fsLR', path='README.md')]
    >>> find('a [link](tf::docs/licenses/MIT.txt) and pdf:x')
    [TfUri(label='', path='docs/licenses/MIT.txt')]
    """
    return [TfUri(m.group('label'), m.group('path').rstrip(TRAILING)) for m in URI.finditer(text)]


def pages(files: list[str]) -> list[str]:
    """The files of a template whose TemplateFlow URIs are checked: Markdown pages and LICENSE.

    >>> pages(['LICENSE', 'README.md', 'docs/atlases/A.md', 'tpl-X_T1w.json', 'docs/x.txt'])
    ['LICENSE', 'README.md', 'docs/atlases/A.md']
    """
    return [p for p in files if p.endswith('.md') or p == 'LICENSE']
