"""The words of what the agent said, and when a transcript is their echo."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Final, Self, final

__all__ = ["SpokenWords", "Utterance", "is_slip"]

# A sign before a number is part of its word: "-20" is not "20".
_WORD: Final = re.compile(r"(?:(?<!\w)[-+](?=\d))?[\w']+")
# Speech recognizers and models write a typographic apostrophe for "don't" and
# a true minus for a negative number.
_APOSTROPHES: Final = {0x2019: "'", 0x2018: "'", 0x02BC: "'", 0x2212: "-"}
_MIN_PREFIX_WORDS: Final = 3  # Fewer words could be a real "yes, do that".
_ALIGNED: Final = 0.75  # Share of heard words that must be the agent's, in place.
_FUZZY_WORDS: Final = 8  # Phrases at least this long may have a wrong word.
_CUT_SLACK: Final = 2  # Words heard past a cut reply's recorded text.
_SHORT_WORD: Final = 5  # Words this short or shorter must look more alike.
_SHORT_BAR: Final = 0.8
_LONG_BAR: Final = 0.7
# Words whose change alters no instruction; any other differing word is content.
_FUNCTION_WORDS: Final = frozenset(
    {"a", "an", "the", "to", "of", "in", "on", "at", "as", "and", "or", "so"}
    | {"is", "it", "that", "this", "for", "with", "but"}
)
# Words that name a value: swapping one for another changes what was asked, however
# alike they are spelled.
_VALUES: Final = frozenset(
    {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
    | {"january", "february", "march", "april", "may", "june", "july", "august"}
    | {"september", "october", "november", "december"}
    | {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight"}
    | {"nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen"}
    | {"sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty", "forty"}
    | {"fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand"}
)


def is_slip(said: str, heard: str) -> bool:
    """Return whether the *heard* word is the *said* word, garbled.

    A digit anywhere, or two different names of a day, month or number,
    is a changed value: never a slip, however close the spelling. Other
    words must be spelled alike, and a short word more alike than a long.
    """
    if said == heard or {said, heard} <= _FUNCTION_WORDS:
        return True
    if _is_changed_value(said, heard):
        return False
    bar = _SHORT_BAR if min(len(said), len(heard)) <= _SHORT_WORD else _LONG_BAR
    return SequenceMatcher(None, said, heard).ratio() >= bar


def _is_changed_value(said: str, heard: str) -> bool:
    """Return whether the two words differ in a digit or in a named value."""
    has_digit = any(c.isdigit() for c in said + heard)
    return has_digit or (said in _VALUES and heard in _VALUES)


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

    def echoes(
        self, said: SpokenWords, slack: int = 0, whole: SpokenWords | None = None
    ) -> bool:
        """Return whether these words are the start of *said*, or near it.

        The microphone hears an utterance from its first word, and the person
        cuts in on it, so the transcript is the agent's words cut short. Words
        are compared in place: a phrase of fewer than eight words must match
        every word, because one changed word ("Stop the deployment now" for
        "Start the deployment now") is a different instruction; only a longer
        phrase may have a recognizer's slips, and then only words that look
        like a garbled spelling of the agent's: a different content word
        ("Friday" for "Monday") is the caller changing the instruction. Heard
        words past the end of *said* are an echo only up to *slack*, for a
        reply whose recorded text was cut short, and only when they continue
        *whole*, the reply as first written. A transcript too short to tell
        from a caller's answer must match whole.
        """
        heard = len(self._words)
        if not heard or heard > len(said) + slack:
            return False
        target = self._compared_with(said, whole)
        # A word past the reply as first written is the caller's own.
        return heard <= len(target) and self._is_prefix_of(target)

    def _compared_with(
        self, said: SpokenWords, whole: SpokenWords | None
    ) -> SpokenWords:
        """Return *whole* for words past the cut text, else *said*."""
        if whole and len(self._words) > len(said):
            return whole
        return said

    def _is_prefix_of(self, target: SpokenWords) -> bool:
        """Return whether these words are the start of *target*, or its near echo."""
        heard = len(self._words)
        if heard < _MIN_PREFIX_WORDS:
            return self == target
        if heard < _FUZZY_WORDS:
            return self.aligned(target) == 1.0
        return self.aligned(target) >= _ALIGNED and self._differs_by_noise(target)

    def _differs_by_noise(self, said: SpokenWords) -> bool:
        """Return whether every word that differs is a recognizer's slip."""
        pairs = zip(self._words, said._words, strict=False)
        return all(is_slip(b, a) for a, b in pairs)


@dataclass(frozen=True, slots=True)
class Utterance:
    """One agent utterance an echo can still belong to."""

    words: SpokenWords
    until: float  # The clock time after which nothing is taken for its echo.
    response_id: str | None  # The provider's name for the reply; None when absent.
    said_at: float  # The clock time its text arrived.
    is_played: bool = False  # Whether the speaker accepted any of its audio.
    is_cut: bool = False  # Its text is what was said before the person cut in.
    is_interrupted: bool = False  # The person cut in and no echo has claimed it.
    whole: SpokenWords | None = None  # The reply as first written, once cut.

    def is_echoed_by(self, heard: SpokenWords, now: float) -> bool:
        """Return whether *heard* is this utterance coming back at *now*."""
        slack = _CUT_SLACK if self.is_cut else 0
        return (
            self.is_played
            and now <= self.until
            and heard.echoes(self.words, slack, self.whole)
        )

    def accepts_audio(self, now: float, *, was_speaking: bool) -> bool:
        """Return whether a chunk of audio at *now* is still this reply's.

        Audio opens the next reply when this one's window has closed, or when
        it was played and the speaker had gone quiet before the chunk came.
        """
        return now <= self.until and (was_speaking or not self.is_played)

    def is_named_by(self, original: SpokenWords) -> bool:
        """Return whether a correction quoting *original* names this reply.

        Only a reply the provider gave no id is named by its words.
        """
        return self.response_id is None and self.words == original

    def age(self, now: float) -> float:
        """Return the seconds since its text arrived."""
        return now - self.said_at

    def played_until(self, until: float) -> Self:
        """Return this utterance, its audio accepted, remembered until *until*."""
        return replace(self, until=max(self.until, until), is_played=True)

    def cut_to(self, kept: SpokenWords) -> Self:
        """Return this utterance as what was played before it was cut."""
        return replace(self, words=kept, is_cut=True, whole=self.whole or self.words)

    def interrupted(self) -> Self:
        """Return this utterance, the person having cut in on it."""
        return replace(self, is_interrupted=True)

    def claimed(self) -> Self:
        """Return this utterance, its interruption paired with an echo."""
        return replace(self, is_interrupted=False)
