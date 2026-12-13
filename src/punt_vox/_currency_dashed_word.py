"""Judge where an em-dash-joined word turns literal, so its amounts stay as written."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable
from functools import lru_cache, partial
from itertools import compress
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

    @classmethod
    def is_blocking(cls, piece: str, is_blocked: Callable[[str], bool]) -> bool:
        """Report a literal piece, or one the caller says stays unspoken."""
        return cls.LITERAL.match(piece) is not None or is_blocked(piece)


@final
class DashedWord:
    """The whitespace-delimited word around a matched trailing-sign amount."""

    __slots__ = ("_is_literal",)

    _is_literal: bool

    def __new__(cls, *, is_literal: bool) -> Self:
        self = super().__new__(cls)
        self._is_literal = is_literal
        return self

    @classmethod
    def around(cls, match: Match[str], is_blocked: Callable[[str], bool]) -> Self:
        """Classify the word holding *match*; only dash-joined words turn literal.

        *is_blocked* names a piece whose amount stays unspoken, which leaves the
        amounts after it unspoken too.
        """
        text, start, end = match.string, match.start(), match.end()
        is_joined = EM_DASH in (text[start - 1 : start], text[end : end + 1])
        index = _WordIndex.of(text, is_blocked)
        return cls(is_literal=is_joined and index.is_literal_at(start))

    @property
    def is_literal(self) -> bool:
        """A path anywhere, or an unspoken piece before the amount, keeps it as is."""
        return self._is_literal


@final
class _WordIndex:
    """Locate words by position and classify each word once."""

    __slots__ = ("_is_blocked", "_literal_from", "_spans", "_starts", "_text")

    _text: str
    _is_blocked: Callable[[str], bool]
    _spans: tuple[tuple[int, int], ...]
    _starts: tuple[int, ...]
    _literal_from: dict[int, int]

    def __new__(cls, text: str, is_blocked: Callable[[str], bool]) -> Self:
        self = super().__new__(cls)
        self._text = text
        self._is_blocked = is_blocked
        self._spans = tuple(word.span() for word in _WORD.finditer(text))
        self._starts = tuple(start for start, _ in self._spans)
        self._literal_from = {}
        return self

    @classmethod
    @lru_cache(maxsize=1)
    def of(cls, text: str, is_blocked: Callable[[str], bool]) -> Self:
        """Index *text* once for all the matches of one substitution pass."""
        return cls(text, is_blocked)

    def is_literal_at(self, position: int) -> bool:
        """Say whether the word covering *position* is literal from there on."""
        start, end = self._spans[bisect_right(self._starts, position) - 1]
        if start not in self._literal_from:
            word = self._text[start:end]
            self._literal_from[start] = self._literal_offset(word, self._is_blocked)
        return position - start >= self._literal_from[start]

    @staticmethod
    def _literal_offset(word: str, is_blocked: Callable[[str], bool]) -> int:
        """Return where *word* turns literal: 0 for a path anywhere in it."""
        start = len(_LEADING_WRAPPERS.findall(word)[0])
        rest = word[start:]
        pieces = rest.split(EM_DASH)
        if any(map(DashedPiece.PATH.match, pieces)):
            return 0
        ends = (end.start() for end in _PIECE_END.finditer(rest))
        flags = map(partial(DashedPiece.is_blocking, is_blocked=is_blocked), pieces)
        return start + next(compress(ends, flags), len(rest))
