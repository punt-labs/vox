"""Tell the caller's voice from the agent's own, heard again through the mic."""

from __future__ import annotations

import logging
import re
import time
from collections import deque
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.voxd.conversation_mode.audio_chunk import SAMPLE_RATE_HZ

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["EchoGuard", "SpokenWords"]

logger = logging.getLogger(__name__)

_WORD: Final = re.compile(r"[\w']+")
_MIN_PREFIX_WORDS: Final = 3  # Fewer words could be a real "yes, do that".
_SIMILARITY: Final = 0.75  # Speech recognition misses a word now and then.
_WINDOW_S: Final = 4.0  # Transcription lags the audio it heard by this much.
_TAIL_S: Final = 1.0  # The room keeps ringing after the agent's last sample.
_REMEMBERED: Final = 4  # Utterances an echo can still belong to.
_REPEATS_BEFORE_NOTICE: Final = 3
_BYTES_PER_SECOND: Final = SAMPLE_RATE_HZ * 2  # S16LE mono


@final
class SpokenWords:
    """The words of an utterance, without case or punctuation."""

    __slots__ = ("_words",)
    _words: tuple[str, ...]

    def __new__(cls, text: str) -> Self:
        """Split *text* into lower-cased words."""
        self = super().__new__(cls)
        self._words = tuple(_WORD.findall(text.casefold()))
        return self

    def __eq__(self, other: object) -> bool:
        """Compare by words, so punctuation and case never tell repeats apart."""
        if not isinstance(other, SpokenWords):
            return NotImplemented
        return self._words == other._words

    def __hash__(self) -> int:
        """Hash by the words, with the class so no other type collides."""
        return hash((SpokenWords, self._words))

    def echoes(self, said: SpokenWords) -> bool:
        """Return whether these words are the start of *said*, or near it.

        The microphone hears an utterance from its first word, and the person
        cuts in on it, so the transcript is the agent's words cut short. A
        transcript too short to tell from a caller's answer must match whole.
        """
        heard = len(self._words)
        if not heard:
            return False
        if heard < _MIN_PREFIX_WORDS:
            return self == said
        start = said.first(heard)
        return SequenceMatcher(None, self._words, start).ratio() >= _SIMILARITY

    def first(self, count: int) -> tuple[str, ...]:
        """Return the first *count* words."""
        return self._words[:count]


@final
class EchoGuard:
    """Recognize the agent's voice coming back through the caller's microphone.

    A call whose speaker bleeds into its microphone loops: the agent's words
    are transcribed as the caller, the server answers them, and the answer
    bleeds in again. The guard watches what the agent says and when it is
    speaking. A transcript that echoes it is not a caller turn, and the
    interruption it provokes is not a barge-in. When one utterance comes back
    verbatim three times the loop is real: the agent is told once to say that
    it hears itself, and from then on the caller's audio is ignored whenever
    the agent speaks.
    """

    __slots__ = (
        "_clock",
        "_heard_at",
        "_noticed",
        "_pending",
        "_recent",
        "_repeats",
        "_speaking_until",
    )
    _clock: Callable[[], float]
    _recent: deque[SpokenWords]
    _heard_at: float  # When the agent's text last arrived.
    _speaking_until: float  # When the audio received so far finishes playing.
    _repeats: int  # Verbatim repeats of the newest utterance, not counting it.
    _noticed: bool  # Whether the agent was told it hears itself.
    _pending: bool  # An echo was dropped and its interruption has not arrived.

    def __new__(
        cls,
        clock: Callable[[], float] = time.monotonic,
    ) -> Self:
        """Start a guard that has heard nobody; *clock* reads seconds."""
        self = super().__new__(cls)
        self._clock = clock
        self._recent = deque(maxlen=_REMEMBERED)
        self._heard_at = self._speaking_until = float("-inf")
        self._repeats, self._noticed, self._pending = 0, False, False
        return self

    def note_audio(self, pcm: bytes) -> None:
        """Extend the time the agent is speaking by one chunk of its audio."""
        start = max(self._speaking_until, self._clock())
        self._speaking_until = start + len(pcm) / _BYTES_PER_SECOND

    def note_agent_text(self, text: str) -> bool:
        """Remember what the agent said; return True when it must say it hears itself.

        True comes once per call, on the third verbatim repeat of an utterance.
        """
        said = SpokenWords(text)
        is_repeat = bool(self._recent) and self._recent[-1] == said
        self._repeats = self._repeats + 1 if is_repeat else 0
        self._recent.append(said)
        self._heard_at = self._clock()
        if self._repeats < _REPEATS_BEFORE_NOTICE or self._noticed:
            return False
        self._noticed = True
        logger.info("Call echo loop: the agent heard itself three times")
        return True

    def is_echo(self, transcript: str) -> bool:
        """Return whether *transcript* is the agent's utterance heard again.

        An echo that is dropped arms the interruption that follows it.
        """
        if not self._is_active():
            return False
        heard = SpokenWords(transcript)
        self._pending = any(heard.echoes(said) for said in self._recent)
        return self._pending

    def absorbs_interruption(self) -> bool:
        """Return whether an interruption is the agent's echo, not a barge-in."""
        pending, self._pending = self._pending, False
        return pending or self.is_muted()

    def is_muted(self) -> bool:
        """Return whether the caller is ignored: a loop was found, agent speaking."""
        return self._noticed and self._clock() <= self._speaking_until + _TAIL_S

    def _is_active(self) -> bool:
        """Return whether the agent is speaking or spoke just now."""
        last = max(self._heard_at, self._speaking_until)
        return self._clock() <= last + _WINDOW_S
