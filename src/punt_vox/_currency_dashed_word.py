"""Judge where an em-dash-joined word turns literal, so its amounts stay as written."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable
from itertools import compress
from operator import itemgetter
from re import Match
from typing import Self, final

EM_DASH = "—"

_WORD = re.compile(r"\S+")
# Wrappers and dashes before a word are dropped by speech punctuation, so the
# word's first piece starts after them.
_LEADING_WRAPPERS = re.compile(r"[^\w~/.]*")
_PIECE_END = re.compile(EM_DASH + r"|\Z")


@final
class DashedPiece:
    """The kinds of piece between em dashes that keep a later amount as written."""

    # A path starts at the root, the home or the working directory (or its
    # parent), a drive letter, or names a URL. Other slash words (and/or, 24/7,
    # a/b) are prose, and a lone "/" or "~" names nothing.
    PATH = re.compile(r"(?:/|\.{1,2}/|~|[A-Za-z]:\\)(?=.)|.*://")
    # A piece with a colon or an at sign is code, a time or an address.
    LITERAL = re.compile(rf"{PATH.pattern}|[^:@]*[:@]")
    # The wrappers the amount renderer strips from either end of a piece.
    OPENING_MARKS = "_(\\[{\"'\\u2018\\u201c\\u00ab*"
    CLOSING_MARKS = "_)\\]}\"'\\u2019\\u201d\\u00bb*.,?!:;"

    @classmethod
    def is_path(cls, piece: str) -> bool:
        """Report whether *piece* is a path once its opening wrappers are skipped."""
        wrappers = next(_LEADING_WRAPPERS.finditer(piece))
        return cls.PATH.match(piece, wrappers.end()) is not None


@final
class DashedWords:
    """Classify the words around the trailing-sign amounts of one text."""

    __slots__ = ("_blocks", "_literal_from", "_spans", "_starts", "_text")

    _text: str
    _blocks: Callable[[str], bool]
    _spans: tuple[tuple[int, int], ...]
    _starts: tuple[int, ...]
    # A word's start maps to the offset where it turns literal; None marks a word
    # with no em dash, which joins nothing.
    _literal_from: dict[int, int | None]

    def __new__(cls, text: str, blocks: Callable[[str], bool]) -> Self:
        """Wrap *text*; *blocks* names a piece that leaves later amounts as written."""
        self = super().__new__(cls)
        self._text = text
        self._blocks = blocks
        self._spans = ()
        self._starts = ()
        self._literal_from = {}
        return self

    def is_joined(self, match: Match[str]) -> bool:
        """Report whether the word holding *match* holds an em dash."""
        return EM_DASH in self._text and self._entry(match.start())[1] is not None

    def is_literal(self, match: Match[str]) -> bool:
        """Report whether *match* sits in a path, or after a piece left as written."""
        if EM_DASH not in self._text:
            return False
        start, offset = self._entry(match.start())
        return offset is not None and match.start() - start >= offset

    def _entry(self, position: int) -> tuple[int, int | None]:
        start, end = self._span(position)
        if start not in self._literal_from:
            word = self._text[start:end]
            self._literal_from[start] = (
                self._literal_offset(word, self._blocks) if EM_DASH in word else None
            )
        return start, self._literal_from[start]

    def _span(self, position: int) -> tuple[int, int]:
        if not self._spans:
            self._spans = tuple(map(Match[str].span, _WORD.finditer(self._text)))
            self._starts = tuple(map(itemgetter(0), self._spans))
        return self._spans[bisect_right(self._starts, position) - 1]

    @staticmethod
    def _literal_offset(word: str, blocks: Callable[[str], bool]) -> int:
        """Return where *word*, which holds an em dash, turns literal: 0 for a path."""
        start = len(_LEADING_WRAPPERS.findall(word)[0])
        rest = word[start:]
        pieces = rest.split(EM_DASH)
        if any(map(DashedPiece.is_path, pieces)):
            return 0
        ends = (end.start() for end in _PIECE_END.finditer(rest))
        return start + next(compress(ends, map(blocks, pieces)), len(rest))
