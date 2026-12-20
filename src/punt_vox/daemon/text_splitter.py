"""Split text into chunks that fit a provider's character limit."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

__all__ = ["TextSplitter"]

# Sentence-ending punctuation followed by a space.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


@final
class TextSplitter:
    """Split text into chunks of at most ``max_chars`` characters.

    Sentences are kept whole where they fit; a sentence longer than the
    limit falls back to word boundaries, and a word longer than the limit
    is cut into fixed-size pieces.
    """

    __slots__ = ("_max_chars",)

    _max_chars: int

    def __new__(cls, max_chars: int) -> Self:
        """Create a splitter whose chunks never exceed *max_chars*."""
        if max_chars < 1:
            msg = f"max_chars must be >= 1, got {max_chars}"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._max_chars = max_chars
        return self

    def split(self, text: str) -> list[str]:
        """Return *text* as chunks, each guaranteed ``<= max_chars``.

        Whitespace between sentences packed into one chunk is normalized to
        a single space: TTS engines treat all whitespace identically.
        """
        if len(text) <= self._max_chars:
            return [text]
        sentences = filter(None, _SENTENCE_SPLIT_RE.split(text))
        return self._pack(sentences, self._at_words)

    def _at_words(self, sentence: str) -> list[str]:
        return self._pack(sentence.split(), self._cut)

    def _cut(self, word: str) -> list[str]:
        limit = self._max_chars
        return [word[i : i + limit] for i in range(0, len(word), limit)]

    def _pack(
        self, pieces: Iterable[str], oversized: Callable[[str], list[str]]
    ) -> list[str]:
        """Greedily join *pieces* with spaces; pass a too-long one to *oversized*."""
        chunks: list[str] = []
        current = ""
        for piece in pieces:
            if len(piece) > self._max_chars:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.extend(oversized(piece))
                continue
            candidate = f"{current} {piece}" if current else piece
            if len(candidate) <= self._max_chars:
                current = candidate
            else:
                chunks.append(current)
                current = piece
        if current:
            chunks.append(current)
        return chunks
