"""Move trailing currency signs only where the renderer will then speak them."""

from __future__ import annotations

import re
from typing import Self, final

from punt_vox._currency_dashed_word import EM_DASH
from punt_vox._currency_gap import AmountGap
from punt_vox._currency_suffix import SuffixCurrency
from punt_vox._link_labels import VIBE_TAG_RE
from punt_vox._speech_punctuation import SpeechPunctuation

_UNSPOKEN_SIGN = re.compile(r"[€$£¥₹₩₽]\d")
_WORD = re.compile(r"\S+")
_NEXT = re.compile(r"\s*\S+")


@final
class MovedSigns:
    """Prose whose trailing signs move, each dashed word verified by the renderer.

    The mover predicts what the renderer will do. Rendering the moved word proves
    it: a sign still before a digit that the unmoved word did not show means the
    prediction was wrong, so that word stays exactly as written. Text between such
    words moves as usual.
    """

    __slots__ = ("_prose", "_tag")

    _prose: str
    _tag: str

    def __new__(cls, prose: str, tag_pattern: str) -> Self:
        """Wrap *prose*; *tag_pattern* is the tag grammar, or one that never matches."""
        self = super().__new__(cls)
        self._prose = prose
        self._tag = tag_pattern
        return self

    def text(self) -> str:
        """Return the prose with signs moved, minus the moves that would be lost."""
        parts: list[str] = []
        cursor = 0
        for word in filter(self._is_worse, _WORD.finditer(self._prose)):
            parts += (self._move(self._prose[cursor : word.start()]), word[0])
            cursor = word.end()
        parts.append(self._move(self._prose[cursor:]))
        return "".join(parts)

    def _move(self, prose: str) -> str:
        return SuffixCurrency.move_signs(prose, self._tag)

    def _is_worse(self, word: re.Match[str]) -> bool:
        """Report whether moving signs in a dashed word leaves more unspoken.

        The next token is included: a spaced scale ("5 million€") moves its sign
        across the boundary.
        """
        if EM_DASH not in word[0]:
            return False
        before = self._prose[word.start() : self._through_next(word)]
        after = self._move(before)
        return after != before and self._renders_worse(before, after)

    def _through_next(self, word: re.Match[str]) -> int:
        following = _NEXT.match(self._prose, word.end())
        return following.end() if following else word.end()

    def _renders_worse(self, before: str, after: str) -> bool:
        now = self._unspoken(after)
        return any(now) and any(
            n > t for n, t in zip(now, self._unspoken(before), strict=True)
        )

    def _unspoken(self, text: str) -> tuple[int, int]:
        """Count the signs left before a digit when *text* is rendered.

        The renderer splits a word at a tag when expressive and deletes the tag
        when not; canonicalization runs before that choice, so count both.
        """
        text = AmountGap.respace(text, self._tag)
        spaced, deleted = (
            sum(
                len(_UNSPOKEN_SIGN.findall(core + suffix))
                for core, suffix in map(SpeechPunctuation.split, variant.split())
            )
            for variant in (VIBE_TAG_RE.sub(" ", text), VIBE_TAG_RE.sub("", text))
        )
        return spaced, deleted
