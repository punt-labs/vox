"""Words as they are spoken: the form two renderings of one sentence share."""

from __future__ import annotations

import re
import unicodedata
from typing import Final, final

from punt_vox.voxd.voice_call.spoken_numbers import SpokenNumbers

__all__ = ["SpokenWords"]

# A lone mood tag like "[neutral]": letters and spaces only, and not right after
# a word, so an index such as "items[0]" or "items[x]" is never taken for one.
_MOOD_TAG: Final = re.compile(r"(?<![0-9A-Za-z_\]])\[[A-Za-z][A-Za-z ]{0,30}\]")
_APOSTROPHES: Final = re.compile("['" + chr(0x2018) + chr(0x2019) + chr(0x02BC) + "]")
_TOKEN: Final = re.compile(
    r"(?P<number>(?<![^\W_])\d+(?:[.,]\d+)*)"
    r"|(?P<mark>[$€£¥%<>=\[\]+-])"
    r"|(?P<boundary>[.,;:?!\n])"
    r"|(?P<word>[^\W_]+)"
)
_PREFIXES: Final = frozenset("$€£¥+-")
_KEPT_MARKS: Final = frozenset("<>=[]")
_NUMERIC: Final = re.compile(r"[-+$€£¥]*\d")
_SIGN_WORDS: Final = {"minus": "-", "plus": "+"}
# Words that scale or extend a number. A match that ends in a number and is
# followed by one of these was cut off inside a bigger number.
_EXTENDS: Final = frozenset(
    {"hundred", "thousand", "million", "billion", "trillion", "point", "percent"}
)
_SCALES: Final = {"hundred": 100, "thousand": 1000}

type _Item = tuple[str, str]  # A kind (number, mark or word) and its text.


@final
class SpokenWords:
    """Compare what was said with what was meant, by words and not characters.

    A language model reads ``Thread 1:`` as "Thread one:", drops or doubles a
    full stop, spaces a sign or a percent from its number and prefixes a mood
    tag, so a read-back is never repeated character for character. Both sides
    are reduced to one stream of tokens: lowercase words, numbers as digits (a
    spoken "twenty one" is ``21``), a sign, currency or percent attached to its
    number, and brackets and comparison symbols as tokens of their own.
    """

    __slots__ = ()

    @classmethod
    def said(cls, text: str) -> tuple[str, ...]:
        """Return the tokens of what the agent said: its mood tags are not speech.

        An agent's reply may carry tags like ``[neutral]`` that are never
        voiced, so they are dropped from this side only.
        """
        return cls._tokens(_MOOD_TAG.sub(" ", text))

    @classmethod
    def meant(cls, text: str) -> tuple[str, ...]:
        """Return the tokens the daemon's read-back means the person to hear.

        Bracketed text is kept: a tag-shaped span the daemon wrote would be
        stripped from a reply, so it can never ride along unheard.
        """
        return cls._tokens(text)

    @classmethod
    def contains(cls, said: tuple[str, ...], meant: tuple[str, ...]) -> bool:
        """Return whether ``meant`` appears unbroken in ``said``.

        A match that stops inside a number does not count: when ``meant`` begins
        or ends with a number, the token beside the match must not be one too.
        """
        if not meant:
            return False
        width = len(meant)
        return any(
            said[i : i + width] == meant and cls._is_whole(said, i, width, meant)
            for i in range(len(said) - width + 1)
        )

    @classmethod
    def _is_whole(
        cls, said: tuple[str, ...], start: int, width: int, meant: tuple[str, ...]
    ) -> bool:
        before = said[start - 1] if start > 0 else ""
        after = said[start + width] if start + width < len(said) else ""
        starts_in_number = cls._is_number(meant[0]) and cls._is_number(before)
        ends_in_number = cls._is_number(meant[-1]) and (
            cls._is_number(after) or after in _EXTENDS
        )
        return not (starts_in_number or ends_in_number)

    @staticmethod
    def _is_number(token: str) -> bool:
        return bool(_NUMERIC.match(token))

    @classmethod
    def _tokens(cls, text: str) -> tuple[str, ...]:
        plain = _APOSTROPHES.sub("", unicodedata.normalize("NFKC", text).casefold())
        return tuple(cls._attach(cls._numbered(cls._lex(plain))))

    @staticmethod
    def _lex(plain: str) -> list[_Item]:
        items: list[_Item] = []
        for found in _TOKEN.finditer(plain):
            kind = str(found.lastgroup)
            text = found[0]
            if kind == "mark" and text in "+-":
                # A hyphen or plus between letters or digits is no sign.
                before = plain[found.start() - 1 : found.start()]
                after = plain[found.end() : found.end() + 1]
                if before.isalnum() and after.isalnum():
                    continue
            items.append((kind, text))
        return items

    @classmethod
    def _numbered(cls, items: list[_Item]) -> list[_Item]:
        """Replace each run of number words by the one digit token it spells."""
        out: list[_Item] = []
        i = 0
        while i < len(items):
            kind, text = items[i]
            if kind == "word" and SpokenNumbers.starts(text):
                run = cls._run(items, i)
                digits, used = SpokenNumbers.read([t for _, t in items[i : i + run]])
                out.append(("number", digits))
                i += used
            elif kind == "number":
                merged, used = cls._scaled(items, i)
                out.append(("number", merged))
                i += used
            else:
                out.append((kind, text))
                i += 1
        return out

    @staticmethod
    def _run(items: list[_Item], start: int) -> int:
        """Return how many words in a row begin at ``start``; punctuation ends it."""
        run = 0
        while start + run < len(items) and items[start + run][0] == "word":
            run += 1
        return run

    @classmethod
    def _scaled(cls, items: list[_Item], i: int) -> tuple[str, int]:
        """Join a plain digit number to a following "thousand", "hundred" or "point".

        Only words that follow with nothing between: punctuation ends a number.
        """
        text = items[i][1]
        if not text.isdecimal() or (text != "0" and text.startswith("0")):
            return text, 1
        follower = items[i + 1] if i + 1 < len(items) else ("", "")
        if follower[1] in _SCALES and follower[0] == "word":
            return str(int(text) * _SCALES[follower[1]]), 2
        if follower == ("word", "point"):
            return cls._decimal(items, i)
        return text, 1

    @classmethod
    def _decimal(cls, items: list[_Item], i: int) -> tuple[str, int]:
        """Join ``N point D`` (digit words or one digit number) into ``N.D``."""
        text = items[i][1]
        after = [t for _, t in items[i + 2 : i + 2 + cls._run(items, i + 2)]]
        fraction, used = SpokenNumbers.fraction(after)
        if fraction:
            return f"{text}.{fraction}", 2 + used
        spelled = items[i + 2] if i + 2 < len(items) else ("", "")
        if spelled[0] == "number" and spelled[1].isdecimal():
            return f"{text}.{spelled[1]}", 3
        return text, 1

    @classmethod
    def _attach(cls, items: list[_Item]) -> list[str]:
        """Join a sign, currency or percent to its number, whatever sits between."""
        tokens: list[str] = []
        i = 0
        while i < len(items):
            prefix, i = cls._prefix(items, i)
            if i < len(items) and items[i][0] == "number":
                number, i = cls._number(items, i, prefix)
                tokens.append(number)
            elif not prefix:
                kind, text = items[i]
                if kind == "word" or text in _KEPT_MARKS:
                    tokens.append(text)
                i += 1
        return tokens

    @classmethod
    def _prefix(cls, items: list[_Item], i: int) -> tuple[str, int]:
        """Return the signs and currency symbols at ``i``, and where they end."""
        prefix = ""
        while i < len(items) and cls._is_prefix(items, i):
            prefix += cls._prefix_of(items[i])
            i += 1
        return prefix, i

    @classmethod
    def _number(cls, items: list[_Item], i: int, prefix: str) -> tuple[str, int]:
        """Return the number at ``i`` with its prefix and percent, and the end."""
        number = prefix + items[i][1]
        if cls._is_percent(items, i + 1):
            return number + "%", i + 2
        return number, i + 1

    @staticmethod
    def _is_prefix(items: list[_Item], i: int) -> bool:
        kind, text = items[i]
        follows_number = i + 1 < len(items) and items[i + 1][0] in {"number", "mark"}
        if kind == "mark":
            return text in _PREFIXES and follows_number
        return kind == "word" and text in _SIGN_WORDS and follows_number

    @staticmethod
    def _prefix_of(item: _Item) -> str:
        kind, text = item
        return _SIGN_WORDS[text] if kind == "word" else text

    @staticmethod
    def _is_percent(items: list[_Item], i: int) -> bool:
        if i >= len(items):
            return False
        kind, text = items[i]
        return text == "%" or (kind == "word" and text == "percent")
