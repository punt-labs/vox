"""Locate CommonMark inline-code spans in the original speech input."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from typing import Self, final

from punt_vox.daemon.speech._currency_code_sign import spell_code_signs
from punt_vox.daemon.speech._currency_prose import canonical_amounts
from punt_vox.daemon.speech._link_labels import VIBE_TAG_RE, LinkLabels, LinkSpan
from punt_vox.daemon.speech._speech_markdown import CodeSpan, SpeechMarkdown

_WORD = re.compile(r"\S+")
_CODE_PATH_RE = re.compile(r"^(?:\$[a-zA-Z_]\w*|[\w.~+-]*)\\?/")


def is_code_path(text: str) -> bool:
    """Recognize paths inside or directly adjacent to an inline span."""
    unwrapped = text.lstrip("`'\"\u2018\u2019\u201c\u201d([{<")
    return _CODE_PATH_RE.match(unwrapped) is not None


def spell_code(text: str, *, in_path: bool) -> str:
    """Spell each code token's currency sign, leaving an attached path alone."""
    attached = _WORD.match(text) if in_path else None
    start = attached.end() if attached else 0
    return text[:start] + _WORD.sub(_spell_token, text[start:])


def _spell_token(match: re.Match[str]) -> str:
    token = match[0]
    return token if is_code_path(token) else spell_code_signs(token)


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
            lambda body, in_path: spell_code(body, in_path=in_path).replace(
                "](", "] ("
            ),
            lambda start, end: canonical_amounts(labels.prose(text, start, end), tag),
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
                in_path = is_code_path(text[word.start() : opening])
            yield in_path, start, end
