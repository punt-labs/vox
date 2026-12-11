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
_FUZZY_WORDS: Final = 8  # Phrases at least this long may have a wrong word.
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

    def __len__(self) -> int:
        """Return how many words were spoken."""
        return len(self._words)

    def __str__(self) -> str:
        """Return the words, one space apart."""
        return " ".join(self._words)

    def without_partial_last(self, said: SpokenWords) -> SpokenWords:
        """Return these words less the last, unless *said* has it whole there.

        A cut can fall mid-word, leaving a fragment that is no word of the
        reply; a last word that is the reply's own word in place was complete.
        """
        last = len(self._words) - 1
        if last < 0:
            return self
        if last < len(said._words) and said._words[last] == self._words[last]:
            return self
        kept = SpokenWords("")
        kept._words = self._words[:last]
        return kept

    def aligned(self, said: SpokenWords) -> float:
        """Return the share of the words compared that match *said* in place.

        Only the words both sides have are compared, so a transcript longer
        than *said* is judged on the part *said* covers.
        """
        compared = min(len(self._words), len(said._words))
        if not compared:
            return 0.0
        same = sum(a == b for a, b in zip(self._words, said._words, strict=False))
        return same / compared

    def echoes(self, said: SpokenWords, slack: int = 0) -> bool:
        """Return whether these words are the start of *said*, or near it.

        The microphone hears an utterance from its first word, and the person
        cuts in on it, so the transcript is the agent's words cut short. Words
        are compared in place: a phrase of fewer than eight words must match
        every word, because one changed word ("Stop the deployment now" for
        "Start the deployment now") is a different instruction; only a longer
        phrase may have a recognizer's slips. Heard words past the end of
        *said* are an echo only up to *slack*, for a reply whose recorded text
        was cut short. A transcript too short to tell from a caller's answer
        must match whole.
        """
        heard = len(self._words)
        if not heard or heard > len(said._words) + slack:
            return False
        if heard < _MIN_PREFIX_WORDS:
            return self == said
        needed = _ALIGNED if heard >= _FUZZY_WORDS else 1.0
        return self.aligned(said) >= needed


@dataclass(frozen=True, slots=True)
class Utterance:
    """One agent utterance an echo can still belong to."""

    words: SpokenWords
    until: float  # The clock time after which nothing is taken for its echo.
    response_id: str | None  # The provider's name for the reply; None when absent.
    said_at: float  # The clock time its text arrived.
    is_played: bool = False  # Whether the speaker accepted any of its audio.
    is_cut: bool = False  # Its text is what was said before the person cut in.

    def is_echoed_by(self, heard: SpokenWords, now: float) -> bool:
        """Return whether *heard* is this utterance coming back at *now*."""
        slack = _CUT_SLACK if self.is_cut else 0
        return self.is_played and now <= self.until and heard.echoes(self.words, slack)

    def age(self, now: float) -> float:
        """Return the seconds since its text arrived."""
        return now - self.said_at

    def played_until(self, until: float) -> Self:
        """Return this utterance, its audio accepted, remembered until *until*."""
        return replace(self, until=max(self.until, until), is_played=True)

    def cut_to(self, kept: SpokenWords) -> Self:
        """Return this utterance as what was played before it was cut."""
        return replace(self, words=kept, is_cut=True)
