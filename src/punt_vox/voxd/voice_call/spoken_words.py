"""Words as they are spoken: the form two renderings of one sentence share."""

from __future__ import annotations

import re
import unicodedata
from typing import Final, final

__all__ = ["SpokenWords"]

_MOOD_TAG: Final = re.compile(r"\[[^\]\n]{0,40}\]")
_APOSTROPHES: Final = re.compile("['" + chr(0x2018) + chr(0x2019) + chr(0x02BC) + "]")
# A number keeps its sign, currency and percent, and its decimal or thousands
# separators: "-5", "$100", "50%", "1.5" and "1,000" differ from "5", "100",
# "50", "15" and "1000". A hyphen inside a word or code is no sign, so a number
# only takes a sign when nothing alphanumeric comes right before it.
_TOKEN: Final = re.compile(
    r"(?P<number>(?<![^\W_])(?:[-+]?[$\u20ac\u00a3\u00a5]?|[$\u20ac\u00a3\u00a5][-+]?)"
    r"\d+(?:[.,]\d+)*%?)"
    r"|(?P<symbol>[<>=])"
    r"|(?P<word>[^\W_]+)"
)
_ONES: Final = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
_TENS: Final = (
    "",
    "",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
)
_LIMIT: Final = 1_000_000


@final
class SpokenWords:
    """Compare what was said with what was meant, by words and not characters.

    A language model reads ``Thread 1:`` as "Thread one:", drops or doubles a
    full stop, quotes differently and prefixes a mood tag, so a read-back is
    never repeated character for character. Both sides are reduced to the same
    lowercase words, with digits spelled out, and then compared.
    """

    __slots__ = ()

    @classmethod
    def said(cls, text: str) -> tuple[str, ...]:
        """Return the words of what the agent said: its mood tags are not speech.

        An agent's reply may carry tags like ``[neutral]`` that are never
        voiced, so they are dropped from this side only.
        """
        return cls._tokens(_MOOD_TAG.sub(" ", text))

    @classmethod
    def meant(cls, text: str) -> tuple[str, ...]:
        """Return the words the daemon's read-back means the person to hear.

        Bracketed text is kept: a tag-shaped span the daemon wrote would be
        stripped from a reply, so it can never ride along unheard.
        """
        return cls._tokens(text)

    @classmethod
    def _tokens(cls, text: str) -> tuple[str, ...]:
        """Return the spoken words of ``text``: no punctuation, whole numbers spelled.

        Only a plain whole number (no sign, separator, percent or leading zero)
        is spelled as words; anything else that carries meaning stays exact.
        """
        plain = _APOSTROPHES.sub("", unicodedata.normalize("NFKC", text).casefold())
        tokens: list[str] = []
        for found in _TOKEN.finditer(plain):
            if found["number"] is not None:
                tokens.extend(cls._number(found["number"]))
            else:
                tokens.append(found[0])
        return tuple(tokens)

    @staticmethod
    def contains(said: tuple[str, ...], meant: tuple[str, ...]) -> bool:
        """Return whether ``meant`` appears unbroken in ``said``."""
        if not meant:
            return False
        width = len(meant)
        return any(said[i : i + width] == meant for i in range(len(said) - width + 1))

    @classmethod
    def _number(cls, text: str) -> list[str]:
        """Spell a plain whole number; keep every other number as written."""
        plain = text.isdecimal() and (text == "0" or not text.startswith("0"))
        return cls._cardinal(int(text)) if plain and int(text) < _LIMIT else [text]

    @classmethod
    def _cardinal(cls, number: int) -> list[str]:
        if number < len(_ONES):
            return [_ONES[number]]
        if number < 100:
            tens, ones = divmod(number, 10)
            return [_TENS[tens], *([_ONES[ones]] if ones else [])]
        size, name = (1000, "thousand") if number >= 1000 else (100, "hundred")
        high, rest = divmod(number, size)
        return [*cls._cardinal(high), name, *(cls._cardinal(rest) if rest else [])]
