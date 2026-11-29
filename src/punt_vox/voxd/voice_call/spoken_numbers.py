"""Spoken cardinal numbers as the digits they stand for."""

from __future__ import annotations

from typing import Final, final

__all__ = ["SpokenNumbers"]

_UNITS: Final = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_TENS: Final = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_DIGITS: Final = {word: str(value) for word, value in _UNITS.items() if value < 10}


@final
class SpokenNumbers:
    """Read the longest number a run of words spells, as one digit token.

    Reading digits from words, not words from digits, lets two renderings of a
    number share one token: "twenty one" and "21" are both ``21``. The longest
    number is read, so a number cannot be extended by more number words: "twenty
    one" is never "20" followed by "one".
    """

    __slots__ = ()

    @classmethod
    def starts(cls, word: str) -> bool:
        """Return whether ``word`` can begin a spoken number."""
        return word in _UNITS or word in _TENS

    @classmethod
    def read(cls, words: list[str]) -> tuple[str, int]:
        """Return the digits of the number ``words`` begins with, and its length.

        ``words`` begins with a number word (see :meth:`starts`).
        """
        digits = cls._digit_run(words)
        if len(digits) >= 2 and digits[0] == "0":
            # "zero zero seven": a code with leading zeros, kept exact.
            return cls._point("".join(digits), words, len(digits))
        value, used = cls._cardinal(words)
        return cls._point(str(value), words, used)

    @classmethod
    def fraction(cls, words: list[str]) -> tuple[str, int]:
        """Return the digits of the spoken digit words ``words`` begins with."""
        run = cls._digit_run(words)
        return "".join(run), len(run)

    @classmethod
    def _point(cls, whole: str, words: list[str], used: int) -> tuple[str, int]:
        """Add a decimal part when "point" and digit words follow."""
        after = words[used + 1 :]
        if used < len(words) and words[used] == "point" and cls._digit_run(after):
            fraction = cls._digit_run(after)
            return f"{whole}.{''.join(fraction)}", used + 1 + len(fraction)
        return whole, used

    @staticmethod
    def _digit_run(words: list[str]) -> list[str]:
        run: list[str] = []
        for word in words:
            if word not in _DIGITS:
                break
            run.append(_DIGITS[word])
        return run

    @classmethod
    def _cardinal(cls, words: list[str]) -> tuple[int, int]:
        """Read a whole number below a million, as far as the words go."""
        value, used = cls._below_thousand(words)
        if used < len(words) and words[used] == "thousand" and used > 0:
            value *= 1000
            used += 1
            extra, more = cls._below_thousand(words[used:])
            value, used = value + extra, used + more
        return value, used

    @classmethod
    def _below_thousand(cls, words: list[str]) -> tuple[int, int]:
        value, used = cls._below_hundred(words)
        if used and 1 <= value <= 9 and used < len(words) and words[used] == "hundred":
            value *= 100
            used += 1
            extra, more = cls._below_hundred(words[used:])
            value, used = value + extra, used + more
        return value, used

    @staticmethod
    def _below_hundred(words: list[str]) -> tuple[int, int]:
        if not words:
            return 0, 0
        word = words[0]
        if word in _TENS:
            value = _TENS[word]
            if len(words) > 1 and 1 <= _UNITS.get(words[1], 0) <= 9:
                return value + _UNITS[words[1]], 2
            return value, 1
        if word in _UNITS:
            return _UNITS[word], 1
        return 0, 0
