"""Canonicalize prose amounts before whitespace tokenization."""

from __future__ import annotations

import re
from typing import Final, Self, final

from punt_vox.daemon.speech._currency_gap import AmountGap
from punt_vox.daemon.speech._currency_moved import MovedSigns


@final
class ProseCurrency:
    """Prepare prose-only amount forms for the shared money renderer.

    Holds the tag grammar the prose is written under, so one instance
    canonicalizes any number of prose strings that share those tags.
    """

    __slots__ = ("_tag_pattern",)
    # A regex that never matches stands in for the tags of plain prose.
    _NO_TAGS: Final = r"(?!)"
    _tag_pattern: str

    def __new__(
        cls,
        tag: re.Pattern[str] | None,  # Plain prose has no expressive tag boundaries.
    ) -> Self:
        """Bind the tag grammar, or one that never matches for plain prose."""
        self = super().__new__(cls)
        self._tag_pattern = tag.pattern if tag is not None else cls._NO_TAGS
        return self

    def canonical(self, prose: str) -> str:
        """Move trailing signs, join written scales, and keep tagged amounts apart."""
        moved = MovedSigns(prose, self._tag_pattern).text()
        return AmountGap(self._tag_pattern).respace(moved)
