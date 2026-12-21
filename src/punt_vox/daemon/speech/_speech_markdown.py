"""Locate inline Markdown syntax without re-rendering surrounding prose."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple, Self, cast, final

from markdown_it.rules_inline import backtick

from punt_vox.daemon.speech import _speech_parser as md
from punt_vox.daemon.speech._markdown_offsets import MarkdownOffsets

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from markdown_it.rules_inline import StateInline
    from markdown_it.token import Token


class CodeSpan(NamedTuple):
    opening: int
    start: int
    end: int


@final
class SpeechMarkdown:
    """One speech Markdown text, parsed with offsets into the original input."""

    __slots__ = ("_text", "_vibed")
    _text: str
    _vibed: bool

    def __new__(cls, text: str, *, vibed: bool) -> Self:
        """Hold *text*; *vibed* says whether expressive tags may appear in it."""
        self = super().__new__(cls)
        self._text = text
        self._vibed = vibed
        return self

    def spans(self) -> Iterator[CodeSpan | md.LinkSpan]:
        """Yield code, link, and image bounds from the original Markdown parse."""
        text = self._text
        if "`" not in text and "](" not in text:
            return
        for content, children, lines in self._inline_sources():
            offsets = MarkdownOffsets(text).from_content(lines, content)
            for child, relative in SpeechMarkdown._source_tokens(children):
                if span := SpeechMarkdown._source_span(child, relative, offsets):
                    yield span

    @staticmethod
    def _source_span(
        token: Token, offset: int, positions: dict[int, int]
    ) -> CodeSpan | md.LinkSpan | None:
        at = positions.get
        if token.type == "code_inline":
            opening, end = cast("tuple[int, int]", token.meta[md.SOURCE_OFFSET])
            width = len(token.markup)
            code = at(offset + opening), at(offset + end - width)
            if None not in code:
                start, close = cast("tuple[int, int]", code)
                return CodeSpan(start, start + width, close)
        elif isinstance(bounds := token.meta.get(md.SOURCE_OFFSET), md.LabelBounds):
            opening, label_end, end = bounds.opening, bounds.label_end, bounds.close
            return SpeechMarkdown._label_span(
                (at(offset + opening), at(offset + label_end), at(offset + end)),
                width=bounds.prefix_width,
            )
        return None

    @staticmethod
    def _label_span(
        bounds: tuple[int | None, int | None, int | None], *, width: int
    ) -> md.LinkSpan | None:
        if None in bounds:
            return None
        start, label_end, close = cast("tuple[int, int, int]", bounds)
        return md.LinkSpan((start - width, start + 1), label_end, close + 1)

    def _inline_sources(self) -> Iterator[tuple[str, list[Token], list[int]]]:
        text = self._text
        lines = MarkdownOffsets(text).line_boundaries()
        env = md.SpeechParser.speech_env(vibed=self._vibed)
        for token in SpeechMarkdown._MARKDOWN.parse(text, env):
            if token.type == "inline" and token.map is not None and token.children:
                start, end = token.map
                yield token.content, token.children, lines[start : end + 1]

    @classmethod
    def _source_tokens(
        cls, tokens: Sequence[Token], offset: int = 0
    ) -> Iterator[tuple[Token, int]]:
        for token in tokens:
            yield token, offset
            if token.type == "image" and token.children:
                start = cast("int", token.meta[md.ALT_OPENING])
                yield from cls._source_tokens(token.children, offset + start)

    @staticmethod
    def _code_rule(state: StateInline, *, silent: bool) -> bool:
        start, size = state.pos, len(state.tokens)
        matched = backtick(state, silent)
        if matched and len(state.tokens) > size:
            state.tokens[-1].meta[md.SOURCE_OFFSET] = (start, state.pos)
        return matched

    _MARKDOWN = md.SpeechParser.create()
    _MARKDOWN.inline.ruler.at(
        "backticks",
        lambda state, silent: SpeechMarkdown._code_rule(state, silent=silent),
    )
