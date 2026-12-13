"""Recognize trailing signs and move them before prose amounts."""

from __future__ import annotations

import re
from typing import Self, final

from punt_vox._currency_grammar import UNITS, CurrencyGrammar
from punt_vox._currency_patterns import CurrencyPatterns

_SYMBOLS = "".join(UNITS)
_TRAILING_PUNCTUATION = rf"(?:[^\w\s`{_SYMBOLS}]|_)*"
_DASH = r"[-\u2013]"
_EM_DASH = "\u2014"
_NON_SPACE = re.compile(r"\S*")
# An amount before its slash is a rate, as in $5/month or 5€/month.
_RATE = re.compile(rf"[^\w\s/~.,`]*(?:[{_SYMBOLS}][\d.,]+|[\d.,]+[{_SYMBOLS}])[^/\s]*/")
_PREFIX_RANGE = CurrencyGrammar.prose_pattern("")


@final
class _DashedWord:
    """Classify a whitespace-delimited word that em dashes join."""

    __slots__ = ("_first",)

    _first: str

    def __new__(cls, word: str) -> Self:
        self = super().__new__(cls)
        self._first = word.split(_EM_DASH, 1)[0]
        return self

    @property
    def is_path(self) -> bool:
        """A slash outside a leading amount's rate makes the word a path."""
        return "/" in self._first and _RATE.match(self._first) is None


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
            rf"(?P<range_end>{_DASH}(?:{decimal}|{dotted}|{number}))?"
            rf"(?P<symbol>[{symbols}])"
        )

    @classmethod
    def move_signs(cls, prose: str, tag_pattern: str) -> str:
        """Move suffix signs at prose and tag boundaries."""
        boundary = rf"(?P<boundary>(?<![^\s{_EM_DASH}])|{tag_pattern})"
        return re.sub(
            rf"{boundary}{cls.amount_pattern(_SYMBOLS)}"
            rf"(?:(?P<before_tag>{_TRAILING_PUNCTUATION})"
            rf"(?=(?:{tag_pattern})+(?:\w|[.,]\d))"
            rf"|(?={_TRAILING_PUNCTUATION}(?:(?!\S)|{tag_pattern}|{_EM_DASH})))",
            cls._prefix_amount,
            prose,
        )

    @classmethod
    def _prefix_amount(cls, match: re.Match[str]) -> str:
        if cls._keeps_place(match):
            return match[0]
        amount = match.expand(r"\g<sign>\g<symbol>\g<amount>\g<range_end>")
        leading = match.expand(r"\g<boundary>\g<leading>")
        before_tag = match["before_tag"]
        trailing = "" if before_tag is None else f"{before_tag} "
        return f"{leading}{amount}{trailing}"

    @classmethod
    def _keeps_place(cls, match: re.Match[str]) -> bool:
        """Report a match that is not a prefix amount once its sign moves."""
        return cls._is_dashed_path_word(match) or cls._is_foreign_range(match)

    @staticmethod
    def _is_foreign_range(match: re.Match[str]) -> bool:
        """Report a candidate range that the prefix grammar would not accept."""
        amount = match.expand(r"\g<sign>\g<symbol>\g<amount>\g<range_end>")
        return bool(match["range_end"]) and not _PREFIX_RANGE.fullmatch(amount)

    @staticmethod
    def _is_dashed_path_word(match: re.Match[str]) -> bool:
        """Report a match inside an em-dash-joined path, whose signs stay put."""
        text, start = match.string, match.start()
        if text[start - 1 : start] != _EM_DASH:
            return False
        word = (
            text[:start].rsplit(None, 1)[-1] + _NON_SPACE.findall(text, match.end())[0]
        )
        return _DashedWord(word).is_path
