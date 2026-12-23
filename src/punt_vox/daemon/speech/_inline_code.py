"""Locate CommonMark inline-code spans in the original speech input."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from typing import Self, final

from punt_vox.daemon.speech._code_currency import CodeCurrency
from punt_vox.daemon.speech._currency_prose import ProseCurrency
from punt_vox.daemon.speech._link_labels import VIBE_TAG_RE, LinkLabels, LinkSpan
from punt_vox.daemon.speech._speech_markdown import CodeSpan, SpeechMarkdown

_WORD = re.compile(r"\S+")


@final
class InlineCode:
    """Rewrite inline code without re-rendering the Markdown around it."""

    __slots__ = ("_text",)
    _text: str

    def __new__(cls, text: str) -> Self:
        """Rewrite the code spans of the speech input *text*."""
        self = super().__new__(cls)
        self._text = text
        return self

    def rewrite(self, transform: Callable[[str], str]) -> str:
        """Apply *transform* inside matched spans, leaving delimiters intact."""
        text = self._text
        return self._rewrite(
            self._code(SpeechMarkdown(text, vibed=False).spans()),
            lambda body, _: transform(body),
            lambda start, end: text[start:end],
        )

    def rewrite_currency(self, *, vibed: bool = False) -> str:
        """Prepare Markdown link labels and distinguish prose from code amounts."""
        text = self._text
        tag = VIBE_TAG_RE if vibed else None
        spans = tuple(SpeechMarkdown(text, vibed=vibed).spans())
        labels = LinkLabels([span for span in spans if isinstance(span, LinkSpan)])
        return self._rewrite(
            self._code(spans),
            lambda body, in_path: (
                CodeCurrency(body).spell(in_path=in_path).replace("](", "] (")
            ),
            lambda start, end: ProseCurrency(tag).canonical(
                labels.prose(text, start, end)
            ),
        )

    @staticmethod
    def _code(spans: Iterable[CodeSpan | LinkSpan]) -> Iterator[CodeSpan]:
        return (span for span in spans if isinstance(span, CodeSpan))

    def _rewrite(
        self,
        spans: Iterator[CodeSpan],
        transform: Callable[[str, bool], str],
        prose: Callable[[int, int], str],
    ) -> str:
        """Transform prose separately from code, with path context for code."""
        text = self._text
        parts: list[str] = []
        cursor = 0
        for in_path, start, end in self._with_path_context(spans):
            parts.append(prose(cursor, start))
            parts.append(transform(text[start:end], in_path))
            cursor = end
        parts.append(prose(cursor, len(text)))
        return "".join(parts)

    def _with_path_context(
        self, spans: Iterator[CodeSpan]
    ) -> Iterator[tuple[bool, int, int]]:
        text = self._text
        words = _WORD.finditer(text)
        word = None
        in_path: bool | None = None
        for opening, start, end in spans:
            while word is None or word.end() <= opening:
                word = next(words)
                in_path = None
            if in_path is None:
                in_path = CodeCurrency.is_code_path(text[word.start() : opening])
            yield in_path, start, end
