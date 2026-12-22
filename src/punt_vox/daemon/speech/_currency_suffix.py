"""Recognize trailing signs and move them before prose amounts."""

from __future__ import annotations

import re
import unicodedata
from functools import cache, partial
from itertools import pairwise, starmap
from typing import Self, final

from punt_vox.daemon.speech._currency_dashed_word import (
    EM_DASH,
    DashedPiece,
    DashedWords,
)
from punt_vox.daemon.speech._currency_grammar import UNITS, CurrencyGrammar
from punt_vox.daemon.speech._currency_patterns import CurrencyPatterns

_SYMBOLS = "".join(UNITS)
_TRAILING_PUNCTUATION = rf"(?:[^\w\s`{_SYMBOLS}]|_)*"
_DASH = "[-\\u2013]"
_LETTER = (
    "(?:[^\\W\\d_]|[\\u0300-\\u036f\\u1ab0-\\u1aff\\u1dc0-\\u1dff\\u20d0-\\u20ff])"
)
# Slash-joined units after the sign, as in 5€/month, then an optional possessive.
_RATE = f"(?:/{_LETTER}++)*(?:['\\u2019][sS])?"
# Marks that may close an amount before an em dash and still let it be spoken.
_CLOSING_MARKS = f"[{DashedPiece.CLOSING_MARKS}]*"
_OPENING_MARKS = re.compile(f"[{DashedPiece.OPENING_MARKS}]*")
_TAIL = re.compile(rf"[^\s{EM_DASH}]*")
_GAP = CurrencyGrammar.HORIZONTAL_GAP.pattern


def _is_hidden(before: str, mark: str) -> bool:
    """Report a mark the renderer cannot see, as opposed to an accent on a letter.

    Format characters and accents on nothing are hidden; an accent that follows a
    letter belongs to a rate word the renderer accepts.
    """
    kind = unicodedata.category(mark)
    if kind == "Cf":
        return True
    on_word = before.isalpha() or unicodedata.category(before) == "Mn"
    return kind == "Mn" and not on_word


def _named_unit(symbol: str) -> str:
    """Refuse a sign whose own unit word follows it, as in 5€ euros."""
    unit = "|".join(UNITS[symbol])
    return (
        rf"(?<={re.escape(symbol)})"
        rf"(?!{_GAP}(?:(?i:{CurrencyGrammar.WRITTEN_SCALES}){_GAP})?"
        rf"(?i:{unit})\b(?!['\u2019]\w))"
    )


def _own_unit(symbol: str) -> str:
    """Match the unit word right after its own sign, as in the euros of 5€ euros."""
    unit = "|".join(UNITS[symbol])
    return rf"(?<={re.escape(symbol)}){_GAP}(?i:{unit})\b(?!['\u2019]\w)"


# Moving the sign before an amount that names its unit would say the unit twice,
# so the unit is consumed: the moved sign speaks it. A unit after a written scale
# is left alone, and the sign stays.
_NAMED_UNIT = "(?:" + "|".join(map(_named_unit, UNITS)) + ")"
_OWN_UNIT = "(?P<unit>" + "|".join(map(_own_unit, UNITS)) + ")"
_PREFIX_RANGE = CurrencyGrammar("").spaced_prose_pattern()


@final
class SuffixCurrency:
    """Canonicalize trailing signs using the prefix range grammar as authority."""

    __slots__ = ("_tag",)
    _tag: str

    def __new__(cls, tag_pattern: str) -> Self:
        """Move signs at prose boundaries and at the tags *tag_pattern* matches."""
        self = super().__new__(cls)
        self._tag = tag_pattern
        return self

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

    def move_signs(self, prose: str) -> str:
        """Move suffix signs at prose and tag boundaries."""
        tag_pattern = self._tag
        boundary = rf"(?P<boundary>(?<![^\s{EM_DASH}])|{tag_pattern})"
        words = DashedWords(prose, self.blocks, tag_pattern)
        return re.sub(
            rf"{boundary}{self.amount_pattern(_SYMBOLS)}(?:{_OWN_UNIT}|{_NAMED_UNIT})"
            rf"(?:(?P<before_tag>{_RATE}{_TRAILING_PUNCTUATION})"
            rf"(?=(?:{tag_pattern})+(?:\w|[.,]\d|{EM_DASH}))"
            rf"|(?={_RATE}(?:{_TRAILING_PUNCTUATION}(?:(?!\S)|{tag_pattern})"
            rf"|{_CLOSING_MARKS}{EM_DASH})))",
            partial(self._prefix_amount, words),
            prose,
        )

    @classmethod
    def blocks(cls, piece: str) -> bool:
        """Report a piece that leaves the amounts after it as written."""
        if cls._is_spoken(piece):
            return False
        literal = DashedPiece.LITERAL.match(piece) is not None
        return literal or CurrencyGrammar.SIGN_AFTER_AMOUNT.search(piece) is not None

    @classmethod
    def _prefix_amount(cls, words: DashedWords, match: re.Match[str]) -> str:
        if cls._keeps_place(words, match):
            return match[0]
        leading = match.expand(r"\g<boundary>\g<leading>")
        before_tag = match["before_tag"]
        trailing = "" if before_tag is None else f"{before_tag} "
        gap = cls._tag_gap(match)
        return f"{gap}{leading}{cls._prefix_form(match)}{trailing}"

    @staticmethod
    def _tag_gap(match: re.Match[str]) -> str:
        """Return a space when a tag deleted before a prefix sign would glue words."""
        before = match.string[max(match.start() - 1, 0) : match.start()]
        return " " if match["boundary"] and before.strip() else ""

    @staticmethod
    def _prefix_form(match: re.Match[str]) -> str:
        return match.expand(r"\g<sign>\g<symbol>\g<amount>\g<range_end>\g<scale>")

    @classmethod
    def _keeps_place(cls, words: DashedWords, match: re.Match[str]) -> bool:
        """Report a match whose sign must stay where it is.

        A word joined by em dashes is rendered piece by piece, so its sign moves
        only when the moved piece is one the renderer will speak.
        """
        if words.is_literal(match) or cls._is_foreign_range(match):
            return True
        return words.is_joined(match) and not cls._is_renderable(match)

    @classmethod
    def _is_foreign_range(cls, match: re.Match[str]) -> bool:
        """Report a candidate range that the prefix grammar would not accept."""
        if not match["range_end"]:
            return False
        return _PREFIX_RANGE.fullmatch(cls._prefix_form(match)) is None

    @staticmethod
    def _is_renderable(match: re.Match[str]) -> bool:
        """Report wrappers the renderer strips, with no hidden marks beside the sign."""
        tail = next(_TAIL.finditer(match.string, match.end()))[0]
        marks = " " + (match["before_tag"] or "") + tail
        hidden = any(starmap(_is_hidden, pairwise(marks)))
        return _OPENING_MARKS.fullmatch(match["leading"]) is not None and not hidden

    @classmethod
    def _is_spoken(cls, piece: str) -> bool:
        """Report a piece the renderer speaks whole once its sign has moved."""
        amount = cls._spoken_piece().fullmatch(piece)
        return (
            amount is not None
            and _OPENING_MARKS.fullmatch(amount["leading"]) is not None
        )

    @classmethod
    @cache
    def _spoken_piece(cls) -> re.Pattern[str]:
        """Match a piece whose trailing sign moves when an em dash follows it."""
        return re.compile(rf"{cls.amount_pattern(_SYMBOLS)}{_RATE}{_CLOSING_MARKS}")
