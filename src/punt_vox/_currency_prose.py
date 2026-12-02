"""Canonicalize prose amounts before whitespace tokenization."""

from __future__ import annotations

import re
from typing import final

from punt_vox._currency_gap import AmountGap
from punt_vox._currency_suffix import SuffixCurrency


@final
class ProseCurrency:
    """Prepare prose-only amount forms for the shared money renderer."""

    @classmethod
    def canonicalize(
        cls,
        prose: str,
        *,
        tag: re.Pattern[str] | None,  # Plain prose has no expressive tag boundaries.
    ) -> str:
        """Move trailing signs, join written scales, and keep tagged amounts apart."""
        tag_pattern = cls._tag_pattern(tag)
        moved = SuffixCurrency.move_signs(prose, tag_pattern)
        return AmountGap.respace(moved, tag_pattern)

    @staticmethod
    def _tag_pattern(tag: re.Pattern[str] | None) -> str:
        """Return the tag grammar, or one that never matches in plain prose."""
        return tag.pattern if tag is not None else r"(?!)"
