"""Canonicalize prose amounts before whitespace tokenization."""

from __future__ import annotations

import re

from punt_vox.daemon.speech._currency_gap import respace_amounts
from punt_vox.daemon.speech._currency_moved import move_trailing_signs

# A regex that never matches stands in for the tags of plain prose.
_NO_TAGS = r"(?!)"


def canonical_amounts(
    prose: str,
    tag: re.Pattern[str] | None,  # Plain prose has no expressive tag boundaries.
) -> str:
    """Move trailing signs, join written scales, and keep tagged amounts apart."""
    tag_pattern = _NO_TAGS if tag is None else tag.pattern
    return respace_amounts(move_trailing_signs(prose, tag_pattern), tag_pattern)
