"""A phrase as a short title: whole words, capitalised, within one list row."""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import accumulate
from typing import ClassVar, Final, Self, final

__all__ = ["ShortTitle", "printable_words"]

# Words a title does not capitalise, and never ends on.
_SMALL: Final = re.compile(
    "a|an|and|as|at|by|de|for|from|if|in|into|of|on|or|over|por|that|the|to|under|with|y",
    re.IGNORECASE,
)


def printable_words(text: str) -> list[str]:
    """Return the words of ``text``, split at unprintable characters too."""
    return "".join(c if c.isprintable() else " " for c in text).split()


@final
@dataclass(frozen=True, slots=True)
class ShortTitle:
    """The leading words of a phrase that make a title of at most ``MAX_CHARS``."""

    MAX_CHARS: ClassVar[int] = 32

    words: tuple[str, ...]

    @classmethod
    def of(cls, text: str) -> Self:
        """Return the title ``text`` makes."""
        return cls(tuple(word[: cls.MAX_CHARS] for word in printable_words(text)))

    @property
    def text(self) -> str:
        """Return the title; empty when the phrase has no letter or digit to show."""
        kept = self._without_loose_end(self.words[: self._fitting()])
        title = " ".join(
            [*map(self._capitalised, kept[:1]), *map(self._cased, kept[1:])]
        )
        return title if any(map(str.isalnum, title)) else ""

    def _fitting(self) -> int:
        """Return how many leading words fit, ending where the phrase can end.

        A phrase that is too long is cut before its last "with", "and" or the like,
        so "Slow Typing as if Composing" ends at "Slow Typing", not in mid-thought.
        """
        ends = accumulate(len(word) + 1 for word in self.words)
        fitting = sum(end <= self.MAX_CHARS + 1 for end in ends)
        if fitting == len(self.words):
            return fitting
        joints = [n for n in range(1, fitting) if _SMALL.fullmatch(self.words[n])]
        return max(joints, default=fitting)

    @staticmethod
    def _without_loose_end(words: tuple[str, ...]) -> tuple[str, ...]:
        """Return ``words`` without the small words they end on."""
        while words and _SMALL.fullmatch(words[-1]):
            words = words[:-1]
        return words

    @classmethod
    def _cased(cls, word: str) -> str:
        """Return a word after the first: a small one stays as it is."""
        return word if _SMALL.fullmatch(word) else cls._capitalised(word)

    @staticmethod
    def _capitalised(word: str) -> str:
        """Return ``word`` with a capital, the rest untouched: ``EDM``, ``K-pop``."""
        return word[:1].upper() + word[1:]
