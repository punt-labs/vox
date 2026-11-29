"""Spell every digit and symbol of a read-back as words, so it is read as written."""

from __future__ import annotations

import re
import unicodedata
from typing import Final, final

__all__ = ["ReadBackSpelling"]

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
_WHOLE_DIGITS: Final = 6  # Longer numbers are read digit by digit.
_SEPARATORS: Final = {".": "point", ",": "comma"}
_NAMES: Final = {
    "$": "dollar sign",
    "€": "euro sign",
    "£": "pound sign",
    "¥": "yen sign",
    "%": "percent",
    "+": "plus",
    "<": "less than",
    ">": "greater than",
    "=": "equals",
    "[": "left bracket",
    "]": "right bracket",
    "(": "left parenthesis",
    ")": "right parenthesis",
    "{": "left brace",
    "}": "right brace",
    "/": "slash",
    "\\": "backslash",
    "@": "at sign",
    "#": "hash",
    "&": "and",
    "*": "star",
    "_": "underscore",
    "~": "tilde",
    "^": "caret",
    "|": "bar",
    "`": "backtick",
    ".": "dot",
    ",": "comma",
    ";": "semicolon",
    ":": "colon",
    "!": "exclamation mark",
    "?": "question mark",
}
_BEFORE_STOP: Final = re.compile(r"\s+([.,;:!?]+)(?=[\s\"']|$)")
_QUOTES: Final = "'\"" + "".join(
    chr(c) for c in (0x2018, 0x2019, 0x201C, 0x201D, 0xAB, 0xBB)
)
# A stop is silent punctuation only when it is ONE sentence-ending mark, right
# after a word or number and before whitespace, a closing quote or the end. Any
# other stop (in a run, beside another stop, alone, or between characters, as in
# "../", "rm -rf ." or "a..b") carries meaning and is named.
_TOKEN: Final = re.compile(
    r"(?P<number>\d+(?:[.,]\d+)*)"
    rf"|(?P<stops>(?<=[^\s.,;:!?])[.,;:!?]"
    rf"(?=[{_QUOTES}]*(?:\s|$)|[{_QUOTES}]+[.,;:!?](?:\s|$)))"
    r"|(?P<one>.)",
    re.DOTALL,
)


# Not injective over natural text, and not meant to be: "and" is also how "&" is
# read, "slash" "/", "plus" "+", and "point"/"comma" the separators, and a silent
# sentence stop is not told apart from whitespace. A person hears the same meaning
# either way and the note records what was heard, in words. What is kept distinct
# is everything that could change what is recorded: digits, signs, symbols, stops
# that carry meaning and the boundaries between numbers.
@final
class ReadBackSpelling:
    """Turn a read-back into words only: digits, signs and symbols are named.

    The agent reads a read-back aloud and the gate later compares what it said
    with the words the daemon meant. A digit or a symbol can be said many ways
    ("20" as "twenty" or "twenty one" read on, "items[0]" without its brackets),
    so none is left in the text: each is spelled, the same way every time, and
    two things that differ in meaning never spell to the same words. Sentence
    punctuation at the end of a clause is left as it is; one that joins
    characters ("foo.py", "12:30") is named.
    """

    __slots__ = ()

    @classmethod
    def of(cls, text: str) -> str:
        """Return ``text`` with every digit and symbol spelled as words.

        Raises:
            ValueError: When a character has no name to spell it by.
        """
        plain = unicodedata.normalize("NFKC", text)
        parts: list[str] = []
        for found in _TOKEN.finditer(plain):
            if found["number"] is not None:
                parts.append(f" {cls._number(found['number'])} ")
            elif found["stops"] is not None:
                parts.append(found["stops"])
            else:
                parts.append(cls._character(plain, found.start()))
        spelled = " ".join("".join(parts).split())
        return _BEFORE_STOP.sub(r"\1", spelled)

    @classmethod
    def _character(cls, text: str, i: int) -> str:
        char = text[i]
        if char.isalpha() or char.isspace() or char in _QUOTES:
            return char
        if char == "-":
            return cls._hyphen(text, i)
        return cls._symbol(char)

    @staticmethod
    def _symbol(char: str) -> str:
        """Name a symbol, by the table or else by its Unicode name."""
        if char in _NAMES:
            return f" {_NAMES[char]} "
        category = unicodedata.category(char)
        if category.startswith("M"):
            return char  # A combining mark belongs to its letter.
        name = unicodedata.name(char, "")
        if not name or category.startswith("C"):
            raise ValueError(f"{char!r} cannot be read aloud")
        return f" {name.lower()} "

    @classmethod
    def _hyphen(cls, text: str, i: int) -> str:
        """Name a hyphen unless it only joins the parts of one word or code."""
        before = text[i - 1] if i > 0 else " "
        after = text[i + 1] if i + 1 < len(text) else " "
        if before.isalnum() and after.isalnum():
            return " dash " if before.isdigit() and after.isdigit() else " "
        return " minus " if after.isdigit() or after == "." else " dash "

    @classmethod
    def _number(cls, run: str) -> str:
        """Spell a digit run: the first group as a number, the rest digit by digit."""
        groups = re.split(r"([.,])", run)
        spelled = [cls._whole(groups[0])]
        for separator, digits in zip(groups[1::2], groups[2::2], strict=True):
            spelled += [_SEPARATORS[separator], cls._group(digits)]
        return " ".join(spelled)

    @classmethod
    def _whole(cls, digits: str) -> str:
        """Spell a whole number; a leading zero or a long one goes digit by digit."""
        plain = len(digits) <= _WHOLE_DIGITS and (digits == "0" or digits[0] != "0")
        if plain:
            return cls._cardinal(int(digits))
        # "digits" marks a digit string, so "007" and "0 0 7" are told apart.
        return f"digits {cls._digits(digits)}"

    @classmethod
    def _group(cls, digits: str) -> str:
        """Spell the digits after a separator; "digits" marks two or more.

        So "3.14" (point, digits one four) is not "3.1 4" (point, one, four).
        """
        marker = "digits " if len(digits) > 1 else ""
        return marker + cls._digits(digits)

    @staticmethod
    def _digits(digits: str) -> str:
        return " ".join(_ONES[int(digit)] for digit in digits)

    @classmethod
    def _cardinal(cls, value: int) -> str:
        if value < 100:
            return cls._below_hundred(value)
        size, name = (1000, "thousand") if value >= 1000 else (100, "hundred")
        high, rest = divmod(value, size)
        tail = f" {cls._cardinal(rest)}" if rest else ""
        return f"{cls._cardinal(high)} {name}{tail}"

    @staticmethod
    def _below_hundred(value: int) -> str:
        if value < len(_ONES):
            return _ONES[value]
        tens, ones = divmod(value, 10)
        return _TENS[tens] + (f" {_ONES[ones]}" if ones else "")
