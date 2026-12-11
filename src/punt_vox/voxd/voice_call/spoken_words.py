"""The words of what the agent said, and when a transcript is their echo."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Final, Self, final

__all__ = ["SpokenWords", "Utterance"]

_WORD: Final = re.compile(r"[\w']+")
# Speech recognizers and models write a typographic apostrophe for "don't".
_APOSTROPHES: Final = {0x2019: "'", 0x2018: "'", 0x02BC: "'"}
_MIN_PREFIX_WORDS: Final = 3  # Fewer words could be a real "yes, do that".
_ALIGNED: Final = 0.75  # Share of heard words that must be the agent's, in place.
_CUT_SLACK: Final = 2  # Words heard past a cut reply's recorded text.


@final
class SpokenWords:
    """The words of an utterance, without case or punctuation."""

    __slots__ = ("_words",)
    _words: tuple[str, ...]

    def __new__(cls, text: str) -> Self:
        """Split *text* into lower-cased words."""
        self = super().__new__(cls)
        self._words = tuple(_WORD.findall(text.translate(_APOSTROPHES).casefold()))
        return self

    def __eq__(self, other: object) -> bool:
        """Compare by words, so punctuation and case never tell repeats apart."""
        if not isinstance(other, SpokenWords):
            return NotImplemented
        return self._words == other._words

    def __hash__(self) -> int:
        """Hash by the words, with the class so no other type collides."""
        return hash((SpokenWords, self._words))

    def __bool__(self) -> bool:
        """Return whether any word was spoken."""
        return bool(self._words)

    def __str__(self) -> str:
        """Return the words, one space apart."""
        return " ".join(self._words)

    def echoes(self, said: SpokenWords, slack: int = 0) -> bool:
        """Return whether these words are the start of *said*, or near it.

        The microphone hears an utterance from its first word, and the person
        cuts in on it, so the transcript is the agent's words cut short. Words
        are compared in place: one the recognizer got wrong is a near-match,
        but a transcript that starts elsewhere ("Start it" against "Don't
        start it") is a correction. Heard words past the end of *said* are an
        echo only up to *slack*, for a reply whose recorded text was cut short.
        A transcript too short to tell from a caller's answer must match whole.
        """
        heard = len(self._words)
        if not heard or heard > len(said._words) + slack:
            return False
        if heard < _MIN_PREFIX_WORDS:
            return self == said
        same = sum(a == b for a, b in zip(self._words, said._words, strict=False))
        return same / heard >= _ALIGNED


@dataclass(frozen=True, slots=True)
class Utterance:
    """One agent utterance an echo can still belong to."""

    words: SpokenWords
    until: float  # The clock time after which nothing is taken for its echo.
    response_id: str | None  # The provider's name for the reply; None when absent.
    is_cut: bool = False  # Its text is what was said before the person cut in.

    def is_echoed_by(self, heard: SpokenWords, now: float) -> bool:
        """Return whether *heard* is this utterance coming back at *now*."""
        slack = _CUT_SLACK if self.is_cut else 0
        return now <= self.until and heard.echoes(self.words, slack)

    def lasting_until(self, until: float) -> Self:
        """Return this utterance, remembered at least until *until*."""
        return replace(self, until=max(self.until, until))

    def cut_to(self, kept: SpokenWords) -> Self:
        """Return this utterance as what was played before it was cut."""
        return replace(self, words=kept, is_cut=True)
