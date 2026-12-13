"""Recognize trailing signs and move them before prose amounts."""

from __future__ import annotations

import re
from functools import cache
from typing import final

from punt_vox._currency_dashed_word import EM_DASH, DashedWord
from punt_vox._currency_grammar import UNITS, CurrencyGrammar
from punt_vox._currency_patterns import CurrencyPatterns

_SYMBOLS = "".join(UNITS)
_TRAILING_PUNCTUATION = rf"(?:[^\w\s`{_SYMBOLS}]|_)*"
_DASH = "[-\\u2013]"
_LETTER = (
    "(?:[^\\W\\d_]|[\\u0300-\\u036f\\u1ab0-\\u1aff\\u1dc0-\\u1dff\\u20d0-\\u20ff])"
)
# Slash-joined units after the sign, as in 5€/month, then an optional possessive.
_RATE = f"(?:/{_LETTER}+)*(?:['\\u2019][sS])?"
# Marks that may close an amount before an em dash and still let it be spoken.
_CLOSING_MARKS = "[_)\\]}\"'\\u2019\\u201d\\u00bb*.,?!:;]*"
_UNIT_WORDS = "|".join(word for pair in UNITS.values() for word in pair)
# A unit word that already follows the sign makes moving it say the unit twice.
_NAMED_UNIT = (
    rf"(?!{CurrencyGrammar.HORIZONTAL_GAP.pattern}"
    rf"(?:(?i:{CurrencyGrammar.WRITTEN_SCALES}){CurrencyGrammar.HORIZONTAL_GAP.pattern})?"
    rf"(?i:{_UNIT_WORDS})\b)"
)
_PREFIX_RANGE = CurrencyGrammar.spaced_prose_pattern("")


@final
class SuffixCurrency:
    """Canonicalize trailing signs using the prefix range grammar as authority."""

    @staticmethod
    def amount_pattern(symbols: str) -> str:
        """Match suffix amounts and candidate ranges before a trailing sign."""
        decimal, number = CurrencyPatterns.EURO_DECIMAL, CurrencyPatterns.NUMBER
        sign, dotted = CurrencyPatterns.SIGN, CurrencyPatterns.DOTTED
        # An em dash is a boundary between pieces, never part of the wrappers.
        return (
            rf"(?P<leading>_*[^\w\s~/.,`{symbols}{EM_DASH}]*?)"
            rf"(?P<sign>{sign}?)(?P<amount>{decimal}(?=€|{_DASH})|{number})"
            rf"(?P<range_end>{_DASH}(?:{decimal}|{dotted}|{number}))?"
            rf"(?P<scale>{CurrencyGrammar.SPACED_SCALE})?"
            rf"(?P<symbol>[{symbols}])"
        )

    @classmethod
    def move_signs(cls, prose: str, tag_pattern: str) -> str:
        """Move suffix signs at prose and tag boundaries."""
        boundary = rf"(?P<boundary>(?<![^\s{EM_DASH}])|{tag_pattern})"
        return re.sub(
            rf"{boundary}{cls.amount_pattern(_SYMBOLS)}{_NAMED_UNIT}"
            rf"(?:(?P<before_tag>{_RATE}{_TRAILING_PUNCTUATION})"
            rf"(?=(?:{tag_pattern})+(?:\w|[.,]\d))"
            rf"|(?={_RATE}(?:{_TRAILING_PUNCTUATION}(?:(?!\S)|{tag_pattern})"
            rf"|{_CLOSING_MARKS}{EM_DASH})))",
            cls._prefix_amount,
            prose,
        )

    @classmethod
    def _prefix_amount(cls, match: re.Match[str]) -> str:
        if cls._keeps_place(match):
            return match[0]
        leading = match.expand(r"\g<boundary>\g<leading>")
        before_tag = match["before_tag"]
        trailing = "" if before_tag is None else f"{before_tag} "
        return f"{leading}{cls._prefix_form(match)}{trailing}"

    @staticmethod
    def _prefix_form(match: re.Match[str]) -> str:
        return match.expand(r"\g<sign>\g<symbol>\g<amount>\g<range_end>\g<scale>")

    @classmethod
    def _keeps_place(cls, match: re.Match[str]) -> bool:
        """Report a match that is not a prefix amount once its sign moves."""
        literal = DashedWord.around(match, cls._is_unspoken).is_literal
        return literal or cls._is_foreign_range(match)

    @classmethod
    def _is_foreign_range(cls, match: re.Match[str]) -> bool:
        """Report a candidate range that the prefix grammar would not accept."""
        if not match["range_end"]:
            return False
        return _PREFIX_RANGE.fullmatch(cls._prefix_form(match)) is None

    @classmethod
    def _is_unspoken(cls, piece: str) -> bool:
        """Report a piece whose trailing sign stays put, so it blocks what follows."""
        return (
            CurrencyGrammar.SIGN_AFTER_AMOUNT.search(piece) is not None
            and cls._spoken_piece().fullmatch(piece) is None
        )

    @classmethod
    @cache
    def _spoken_piece(cls) -> re.Pattern[str]:
        """Match a piece whose trailing sign moves when an em dash follows it."""
        return re.compile(rf"{cls.amount_pattern(_SYMBOLS)}{_RATE}{_CLOSING_MARKS}")
