"""Set the spacing inside and around prose amounts before tokenization."""

from __future__ import annotations

import re
from typing import Self, final

from punt_vox.daemon.speech._currency_grammar import UNITS, CurrencyGrammar

_SYMBOLS = "".join(UNITS)
# Wrappers and signs that may open an amount, kept as part of it.
_OPENING = rf"_*[^\w\s~/.,`{_SYMBOLS}]*"
# A letter or a hyphenated word right after the amount makes it a word.
_END = r"(?![^\W_]|-[^\W\d_])"
# Marks that may close an amount before a tag. Range dashes stay out, and an
# amount that meets its tags directly gets no gap before a range dash, so a
# range that spans a tag is still one range once the tag is gone.
_CLOSING = rf"(?:_|[^\w\s~/`{_SYMBOLS}\-\u2013\u2014])*"


@final
class AmountGap:
    """Join written scales to amounts and keep tagged amounts apart.

    Holds the tag grammar that bounds an amount, so one instance respaces any
    number of prose strings written under the same tags.
    """

    __slots__ = ("_tag_pattern",)
    _tag_pattern: str

    def __new__(cls, tag_pattern: str) -> Self:
        """Bind the regex source of the tags that may wrap an amount."""
        self = super().__new__(cls)
        self._tag_pattern = tag_pattern
        return self

    def respace(self, prose: str) -> str:
        """Join written scales, then space amounts that a stripped tag would join."""
        if not re.search(rf"[{_SYMBOLS}]", prose):
            return prose
        tag_pattern = self._tag_pattern
        attached = AmountGap._attach_scale(prose, tag_pattern)
        return AmountGap._keep_apart(attached, tag_pattern)

    @staticmethod
    def _attach_scale(prose: str, tag_pattern: str) -> str:
        boundary = rf"(?P<boundary>(?<![^\s\u2014])|{tag_pattern})"
        currency = CurrencyGrammar(prose).spaced_prose_pattern().pattern
        return re.sub(
            rf"{boundary}(?P<price>{_OPENING}{currency}){_END}",
            AmountGap._remove_scale_gap,
            prose,
        )

    @staticmethod
    def _remove_scale_gap(match: re.Match[str]) -> str:
        return match["boundary"] + CurrencyGrammar.HORIZONTAL_GAP.sub(
            "", match["price"]
        )

    @staticmethod
    def _keep_apart(prose: str, tag_pattern: str) -> str:
        currency = CurrencyGrammar(prose).prose_pattern().pattern
        return re.sub(
            rf"(?:(?<![^\s\u2014])|{tag_pattern}){_OPENING}{currency}{_END}"
            rf"{_CLOSING}(?!(?<=[^\W_])(?:{tag_pattern})+[-\u2013])"
            rf"(?=(?:{tag_pattern})+{_OPENING}[{_SYMBOLS}])",
            r"\g<0> ",
            prose,
        )
