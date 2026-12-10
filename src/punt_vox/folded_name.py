"""A name or relative path, spelled as a case-folding disk sees it."""

from __future__ import annotations

import unicodedata
from typing import Self, final

__all__ = ["FoldedName"]

# A relative path that names the root itself.
_ROOT = "."


@final
class FoldedName:
    """One spelling for every way a folding disk may name the same file.

    macOS opens ``VOX.md`` as ``vox.md`` and a composed accent as the
    decomposed one.  Casefolding the composed form, then composing again,
    gives one text for all of them, so two names are the same file on such a
    disk exactly when their folded names are equal.  Every check in vox that
    asks "is this the same file under another spelling" compares these.

    >>> FoldedName("Café/NOTES.md") == FoldedName("cafe\\u0301/notes.MD")
    True
    """

    __slots__ = ("_text",)
    _text: str

    def __new__(cls, name: str) -> Self:
        """Fold *name*: compose, casefold, and compose what casefolding split."""
        self = super().__new__(cls)
        composed = unicodedata.normalize("NFC", name)
        self._text = unicodedata.normalize("NFC", composed.casefold())
        return self

    @property
    def text(self) -> str:
        """The folded spelling."""
        return self._text

    def contains(self, other: FoldedName) -> bool:
        """Return whether *other* is this relative path or lies below it.

        ``.`` is the root, which holds every relative path: git prints index
        paths with no ``./`` prefix.
        """
        return self._text in {_ROOT, other._text} or other._text.startswith(
            f"{self._text}/"
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FoldedName):
            return NotImplemented
        return self._text == other._text

    def __hash__(self) -> int:
        return hash((FoldedName, self._text))

    def __repr__(self) -> str:
        return f"FoldedName({self._text!r})"

    def __str__(self) -> str:
        return self._text
