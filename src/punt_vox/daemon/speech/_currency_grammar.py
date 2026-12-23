"""The numeric and token grammars shared by speech currency formats."""

from __future__ import annotations

import re
import unicodedata
from typing import Self, final

from punt_vox.daemon.speech._currency_patterns import CurrencyPatterns

UNITS = {
    "$": ("dollar", "dollars"),
    "€": ("euro", "euros"),
    "£": ("pound", "pounds"),
    "¥": ("yen", "yen"),
    "₹": ("rupee", "rupees"),
    "₩": ("won", "won"),
    "₽": ("ruble", "rubles"),
}
SCALES = {
    "k": "thousand",
    "m": "million",
    "b": "billion",
    "thousand": "thousand",
    "million": "million",
    "billion": "billion",
    "trillion": "trillion",
}
_SCALE_PATTERN = "|".join(SCALES)
_WRITTEN_SCALES = "|".join(scale for scale in SCALES if len(scale) > 1)
_SYMBOLS = "".join(UNITS)
_PROSE_AMOUNT = CurrencyPatterns.prose_amount(_SYMBOLS)
_RANGE_END_AMOUNT = CurrencyPatterns.prose_amount(_SYMBOLS, "end_")
_LETTER = r"[^\W\d_]"


@final
class CurrencyGrammar:
    """Recognize attached money using symbol-specific numeric rules."""

    __slots__ = ("_text",)
    _text: str

    def __new__(cls, text: str) -> Self:
        """Build grammars that recognize money in the speech token *text*."""
        self = super().__new__(cls)
        self._text = text
        return self

    CODE_AMOUNT = re.compile(CurrencyPatterns.code_amount(_SYMBOLS))
    HORIZONTAL_GAP = re.compile(r"[^\S\r\n\v\f\x1c-\x1e\x85\u2028\u2029]+")
    WRITTEN_SCALES = _WRITTEN_SCALES
    SPACED_SCALE = rf"{HORIZONTAL_GAP.pattern}(?i:{_WRITTEN_SCALES})"
    # A sign right after a number or a written scale is a trailing sign.
    SIGN_AFTER_AMOUNT = re.compile(rf"(?:\d|(?i:{_WRITTEN_SCALES}))[{_SYMBOLS}]")

    def spaced_prose_pattern(self) -> re.Pattern[str]:
        """Allow horizontal space before a written scale, including in ranges."""
        gap = CurrencyGrammar.HORIZONTAL_GAP.pattern
        return CurrencyGrammar(self._text).prose_pattern(scale_gap=gap)

    def prose_pattern(self, *, scale_gap: str = "") -> re.Pattern[str]:
        """Build the prose grammar with any combining marks present in the text."""
        word = CurrencyGrammar._word_pattern(self._text)
        spaced_scale = rf"{scale_gap}(?i:{_WRITTEN_SCALES})"
        amount_word = rf"{word}|{spaced_scale}"
        return re.compile(
            rf"{_PROSE_AMOUNT}(?P<word>{amount_word})?"
            rf"(?:[-\u2013]{_RANGE_END_AMOUNT}(?P<end_word>{amount_word})?"
            rf"|{CurrencyPatterns.BARE_RANGE}"
            rf"(?P<bare_scale>(?i:{_SCALE_PATTERN})|{spaced_scale})?)?"
            rf"(?P<rates>(?:/{word})*)(?P<possessive>['\u2019][sS])?"
            rf"(?(bare_end)(?![{_SYMBOLS}]))"
        )

    @staticmethod
    def _word_pattern(text: str) -> str:
        """Match letters and any combining marks found in the input."""
        if not text.isascii() and (marks := CurrencyGrammar._combining_marks(text)):
            return rf"{_LETTER}(?:{_LETTER}|[{marks}])*+"
        return rf"{_LETTER}++"

    @staticmethod
    def _combining_marks(text: str) -> str:
        marks = {char for char in text if unicodedata.category(char).startswith("M")}
        return re.escape("".join(sorted(marks)))
