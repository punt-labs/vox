"""Move trailing currency signs only where the renderer will then speak them."""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache
from itertools import chain
from typing import NamedTuple, Self, final

from punt_vox.daemon.speech._currency_amount import CurrencyAmount
from punt_vox.daemon.speech._currency_dashed_word import EM_DASH
from punt_vox.daemon.speech._currency_gap import AmountGap
from punt_vox.daemon.speech._currency_grammar import UNITS, CurrencyGrammar
from punt_vox.daemon.speech._currency_suffix import SuffixCurrency
from punt_vox.daemon.speech._link_labels import VIBE_TAG_RE
from punt_vox.daemon.speech._speech_punctuation import SpeechPunctuation

_SIGN = re.compile(f"[{''.join(UNITS)}]")
# The names the renderer speaks for a sign: the whole unit and its minor unit.
_UNIT_WORD = re.compile(
    r"\b(?:"
    + "|".join(
        re.escape(word)
        for word in (
            *chain.from_iterable(UNITS.values()),
            *CurrencyAmount.minor_unit_words(),
        )
    )
    + r")\b",
    re.IGNORECASE,
)
# A sign the renderer left in front of its digits, as in €20 or €.50.
_RAW_PREFIX = re.compile(f"[{''.join(UNITS)}]\\.?\\d[\\d.,]*")
_WORD = re.compile(r"\S+")
# The token after a dashed word joins it only when it opens with a written scale.
_NEXT = re.compile(rf"{CurrencyGrammar.SPACED_SCALE}\S*")
# A rendering of a longer word is not kept: the cache holds words that repeat.
_CACHEABLE_CHARS = 256


class _Rendering(NamedTuple):
    """What a rendering did with the currency signs of its input."""

    raw: Counter[str]  # amounts left with a prefix sign, as written
    lost: int  # signs neither spoken nor kept


def _renderings(text: str, tag_pattern: str) -> tuple[_Rendering, _Rendering]:
    """Render *text* with its tags split, and with its tags deleted."""
    if len(text) > _CACHEABLE_CHARS:
        return _render(text, tag_pattern)
    return _render_cached(text, tag_pattern)


@lru_cache(maxsize=1024)
def _render_cached(text: str, tag_pattern: str) -> tuple[_Rendering, _Rendering]:
    return _render(text, tag_pattern)


def _render(text: str, tag_pattern: str) -> tuple[_Rendering, _Rendering]:
    text = AmountGap(tag_pattern).respace(text)
    split, deleted = (
        _rendering(variant)
        for variant in (VIBE_TAG_RE.sub(" ", text), VIBE_TAG_RE.sub("", text))
    )
    return split, deleted


def _rendering(text: str) -> _Rendering:
    spoken = " ".join(
        core + suffix
        for core, suffix in (SpeechPunctuation(word).split() for word in text.split())
    )
    kept = len(_SIGN.findall(spoken)) + len(_UNIT_WORD.findall(spoken))
    return _Rendering(
        Counter(_RAW_PREFIX.findall(spoken)), len(_SIGN.findall(text)) - kept
    )


@final
class MovedSigns:
    """Prose whose trailing signs move, each dashed word verified by the renderer.

    The mover predicts what the renderer will do. Rendering the moved word proves
    it: if the moved word shows an amount with a raw prefix sign that the unmoved
    word did not, or loses a sign the unmoved word kept, the prediction was wrong
    and that word stays exactly as written. Text between such words moves as usual.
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
        return SuffixCurrency(self._tag).move_signs(prose)

    def _is_worse(self, word: re.Match[str]) -> bool:
        """Report whether moving signs in a dashed word renders it worse.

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
        pairs = zip(
            _renderings(after, self._tag), _renderings(before, self._tag), strict=True
        )
        return any(now.raw - was.raw or now.lost > was.lost for now, was in pairs)
