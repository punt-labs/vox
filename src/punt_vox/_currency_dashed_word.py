"""Judge whether an em-dash-joined word is a path, whose amounts stay literal."""

from __future__ import annotations

import re
from bisect import bisect_right
from functools import lru_cache
from re import Match
from typing import Self, final

EM_DASH = "\u2014"

_WORD = re.compile(r"\S+")
# A path starts at the root, the home or the working directory, a drive letter,
# or names a URL. Other slash words (and/or, 24/7, a/b) are prose.
PATH_PIECE = re.compile(r"(?:/|\./|~|[A-Za-z]:\\)|.*://")


@final
class DashedWord:
    """The whitespace-delimited word around a matched trailing-sign amount."""

    __slots__ = ("_is_path",)

    _is_path: bool

    def __new__(cls, *, is_path: bool) -> Self:
        self = super().__new__(cls)
        self._is_path = is_path
        return self

    @classmethod
    def around(cls, match: Match[str]) -> Self:
        """Classify the word holding *match*; only dash-joined words can be paths."""
        text, start, end = match.string, match.start(), match.end()
        is_joined = EM_DASH in (text[start - 1 : start], text[end : end + 1])
        return cls(is_path=is_joined and _WordIndex.of(text).is_path_at(start))

    @property
    def is_path(self) -> bool:
        """Any path among the dash-joined segments makes the word a path."""
        return self._is_path


@final
class _WordIndex:
    """Locate words by position and classify each word once."""

    __slots__ = ("_paths", "_spans", "_starts", "_text")

    _text: str
    _spans: tuple[tuple[int, int], ...]
    _starts: tuple[int, ...]
    _paths: dict[int, bool]

    def __new__(cls, text: str) -> Self:
        self = super().__new__(cls)
        self._text = text
        self._spans = tuple(word.span() for word in _WORD.finditer(text))
        self._starts = tuple(start for start, _ in self._spans)
        self._paths = {}
        return self

    @classmethod
    @lru_cache(maxsize=1)
    def of(cls, text: str) -> Self:
        """Index *text* once for all the matches of one substitution pass."""
        return cls(text)

    def is_path_at(self, position: int) -> bool:
        """Classify the word that covers *position*, once per word."""
        start, end = self._spans[bisect_right(self._starts, position) - 1]
        if start not in self._paths:
            self._paths[start] = self._has_path_segment(self._text[start:end])
        return self._paths[start]

    @staticmethod
    def _has_path_segment(word: str) -> bool:
        return any(
            PATH_PIECE.match(segment) is not None for segment in word.split(EM_DASH)
        )
