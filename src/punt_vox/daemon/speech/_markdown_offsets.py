"""Translate CommonMark inline offsets into speech source offsets."""

from __future__ import annotations

import re
from itertools import dropwhile, pairwise
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Sequence

_MARK = re.compile(r"`|\[|\]|\)")
_LINE_END = re.compile(r"\r\n?|\n")


@final
class MarkdownOffsets:
    """Align parsed inline content with its original Markdown lines."""

    __slots__ = ("_text",)
    _text: str

    def __new__(cls, text: str) -> Self:
        """Align parsed inline content with the raw Markdown *text*."""
        self = super().__new__(cls)
        self._text = text
        return self

    def line_boundaries(self) -> list[int]:
        """Return raw line boundaries before CommonMark normalizes newlines."""
        text = self._text
        return [0, *(end.end() for end in _LINE_END.finditer(text)), len(text)]

    def from_content(self, lines: Sequence[int], content: str) -> dict[int, int]:
        """Map inline syntax marks to the raw text, skipping block prefixes."""
        text = self._text
        offsets: dict[int, int] = {}
        position = 0
        raw_lines = (
            (start, text[start:end].replace("\0", "\ufffd"))
            for start, end in pairwise(lines)
        )
        content_lines = content.split("\n")
        first = content_lines[0].lstrip()
        aligned = dropwhile(lambda entry: first not in entry[1], raw_lines)
        for (start, raw), line in zip(aligned, content_lines, strict=False):
            piece = line.lstrip()
            column = raw.find(piece)
            if column >= 0:
                padding = len(line) - len(piece)
                offsets.update(
                    (position + padding + mark.start(), start + column + mark.start())
                    for mark in _MARK.finditer(piece)
                )
            position += len(line) + 1
        return offsets
