"""Recognize trailing signs and move them before prose amounts."""

from __future__ import annotations

import re
from typing import final

from punt_vox._currency_dashed_word import EM_DASH, DashedWord
from punt_vox._currency_grammar import UNITS, CurrencyGrammar
from punt_vox._currency_patterns import CurrencyPatterns

_SYMBOLS = "".join(UNITS)
_TRAILING_PUNCTUATION = rf"(?:[^\w\s`{_SYMBOLS}]|_)*"
_DASH = r"[-\u2013]"
# Slash-joined units after the sign, as in 5€/month: the amount is a rate.
_RATE_TAIL = r"(?:/[^\W\d_]+)*"
_PREFIX_RANGE = CurrencyGrammar.prose_pattern("")


@final
class SuffixCurrency:
    """Canonicalize trailing signs using the prefix range grammar as authority."""

    @staticmethod
    def amount_pattern(symbols: str) -> str:
        """Match suffix amounts and candidate ranges before a trailing sign."""
        decimal, number = CurrencyPatterns.EURO_DECIMAL, CurrencyPatterns.NUMBER
        sign, dotted = CurrencyPatterns.SIGN, CurrencyPatterns.DOTTED
        return (
            rf"(?P<leading>_*[^\w\s~/.,`{symbols}]*?)"
            rf"(?P<sign>{sign}?)(?P<amount>{decimal}(?=€|{_DASH})|{number})"
            rf"(?:(?P<range_end>{_DASH}(?:{decimal}|{dotted}|{number}))"
            rf"|(?P<scale>{CurrencyGrammar.SPACED_SCALE}))?"
            rf"(?P<symbol>[{symbols}])"
        )

    @classmethod
    def move_signs(cls, prose: str, tag_pattern: str) -> str:
        """Move suffix signs at prose and tag boundaries."""
        boundary = rf"(?P<boundary>(?<![^\s{EM_DASH}])|{tag_pattern})"
        return re.sub(
            rf"{boundary}{cls.amount_pattern(_SYMBOLS)}"
            rf"(?:(?P<before_tag>{_TRAILING_PUNCTUATION})"
            rf"(?=(?:{tag_pattern})+(?:\w|[.,]\d))"
            rf"|(?={_RATE_TAIL}{_TRAILING_PUNCTUATION}"
            rf"(?:(?!\S)|{tag_pattern}|{EM_DASH})))",
            cls._prefix_amount,
            prose,
        )

    @classmethod
    def _prefix_amount(cls, match: re.Match[str]) -> str:
        if cls._keeps_place(match):
            return match[0]
        amount = match.expand(r"\g<sign>\g<symbol>\g<amount>\g<scale>\g<range_end>")
        leading = match.expand(r"\g<boundary>\g<leading>")
        before_tag = match["before_tag"]
        trailing = "" if before_tag is None else f"{before_tag} "
        return f"{leading}{amount}{trailing}"

    @classmethod
    def _keeps_place(cls, match: re.Match[str]) -> bool:
        """Report a match that is not a prefix amount once its sign moves."""
        return DashedWord.around(match).is_path or cls._is_foreign_range(match)

    @staticmethod
    def _is_foreign_range(match: re.Match[str]) -> bool:
        """Report a candidate range that the prefix grammar would not accept."""
        amount = match.expand(r"\g<sign>\g<symbol>\g<amount>\g<range_end>")
        return bool(match["range_end"]) and not _PREFIX_RANGE.fullmatch(amount)
