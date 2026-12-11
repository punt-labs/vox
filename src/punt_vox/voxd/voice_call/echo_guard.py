"""Tell the caller's voice from the agent's own, heard again through the mic."""

from __future__ import annotations

import logging
import re
import time
from collections import deque
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.voxd.conversation_mode.audio_chunk import SAMPLE_RATE_HZ

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["EchoGuard", "SpokenWords"]

logger = logging.getLogger(__name__)

_WORD: Final = re.compile(r"[\w']+")
_MIN_PREFIX_WORDS: Final = 3  # Fewer words could be a real "yes, do that".
_ALIGNED: Final = 0.75  # Share of heard words that must be the agent's, in place.
_CUT_SLACK: Final = 2  # Words heard past a cut reply's recorded text.
_WINDOW_S: Final = 4.0  # Transcription lags the audio it heard by this much.
_PENDING_S: Final = 2.0  # An echo's interruption follows it within this time.
_TAIL_S: Final = 1.0  # The room keeps ringing after the agent's last sample.
_REMEMBERED: Final = 4  # Utterances an echo can still belong to.
_ECHOES_BEFORE_NOTICE: Final = 3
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

    def __bool__(self) -> bool:
        """Return whether any word was spoken."""
        return bool(self._words)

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
class _Utterance:
    """One agent utterance an echo can still belong to."""

    words: SpokenWords
    until: float  # The clock time after which nothing is taken for its echo.
    is_cut: bool = False  # Its text is what was said before the person cut in.

    def is_echoed_by(self, heard: SpokenWords, now: float) -> bool:
        """Return whether *heard* is this utterance coming back at *now*."""
        slack = _CUT_SLACK if self.is_cut else 0
        return now <= self.until and heard.echoes(self.words, slack)


@final
class EchoGuard:
    """Recognize the agent's voice coming back through the caller's microphone.

    A call whose speaker bleeds into its microphone loops: the agent's words
    are transcribed as the caller, the server answers them, and the answer
    bleeds in again. The guard watches what the agent says and when it is
    speaking. A transcript that echoes an utterance is not a caller turn, and
    an interruption that follows it is not a barge-in. When three such
    transcripts arrive with no caller turn between them the loop is real: the
    agent is told once to say that it hears itself, and from then on the
    caller's audio is ignored whenever the agent speaks.

    The provider's order is not assumed. The traced open-speaker sessions
    deliver the interruption and the correction before the final transcript of
    the echo, so a transcript is matched against the text the agent actually
    spoke, and an interruption is absorbed only when an echo transcript has
    just been dropped.
    """

    __slots__ = (
        "_clock",
        "_echoes",
        "_is_notice_due",
        "_is_noticed",
        "_pending_until",
        "_said",
        "_speaking_until",
    )
    _clock: Callable[[], float]
    _said: deque[_Utterance]
    _speaking_until: float  # When the audio accepted so far finishes playing.
    _echoes: int  # Echo transcripts since the caller last spoke.
    _is_noticed: bool  # Whether a loop was found, once per call.
    _is_notice_due: bool  # A loop was found and the agent was not told yet.
    _pending_until: float  # Until when the last dropped echo absorbs an interruption.

    def __new__(
        cls,
        clock: Callable[[], float] = time.monotonic,
    ) -> Self:
        """Start a guard that has heard nobody; *clock* reads seconds."""
        self = super().__new__(cls)
        self._clock = clock
        self._said = deque(maxlen=_REMEMBERED)
        self._speaking_until = self._pending_until = float("-inf")
        self._echoes, self._is_noticed, self._is_notice_due = 0, False, False
        return self

    def note_agent_text(self, text: str) -> None:
        """Remember what the agent said; a new response ends the last one's echo."""
        self._said.append(_Utterance(SpokenWords(text), self._clock() + _WINDOW_S))
        self._pending_until = float("-inf")

    def note_correction(self, original: str, corrected: str) -> None:
        """Forget the part of a reply that was never played, keeping what was."""
        said = SpokenWords(original)
        for index in range(len(self._said) - 1, -1, -1):
            if self._said[index].words == said:
                kept = SpokenWords(corrected)
                if kept:
                    self._said[index] = replace(
                        self._said[index], words=kept, is_cut=True
                    )
                else:
                    del self._said[index]
                return

    def note_audio(self, pcm: bytes) -> None:
        """Extend the time the agent is speaking by one accepted chunk of audio."""
        now = self._clock()
        self._speaking_until = max(self._speaking_until, now) + (
            len(pcm) / _BYTES_PER_SECOND
        )
        if self._said:  # The audio belongs to the newest utterance.
            newest = self._said[-1]
            until = max(newest.until, self._speaking_until + _WINDOW_S)
            self._said[-1] = replace(newest, until=until)

    def cut(self) -> None:
        """Note that the agent's playback was flushed: it is not speaking now."""
        self._speaking_until = float("-inf")

    def is_echo(self, transcript: str) -> bool:
        """Return whether *transcript* is an utterance of the agent heard again.

        An echo that is dropped arms the interruption that may follow it.
        """
        heard = SpokenWords(transcript)
        if not heard:
            return False
        now = self._clock()
        if not any(said.is_echoed_by(heard, now) for said in self._said):
            self._echoes, self._pending_until = 0, float("-inf")
            return False
        self._pending_until = now + _PENDING_S
        self._count_echo()
        return True

    def _count_echo(self) -> None:
        """Count a dropped echo; the third in a row is a loop, found once."""
        self._echoes += 1
        if self._echoes < _ECHOES_BEFORE_NOTICE or self._is_noticed:
            return
        self._is_noticed = self._is_notice_due = True
        logger.info("Call echo loop: the agent heard itself %d times", self._echoes)

    def take_notice(self) -> bool:
        """Return True once, when a loop was found and the agent must say so."""
        due, self._is_notice_due = self._is_notice_due, False
        return due

    def absorbs_interruption(self) -> bool:
        """Return whether an interruption is the agent's echo, not a barge-in."""
        pending = self._clock() <= self._pending_until
        self._pending_until = float("-inf")
        return pending or self.is_muted()

    def is_muted(self) -> bool:
        """Return whether the caller is ignored: a loop was found, agent speaking."""
        return self._is_noticed and self._clock() <= self._speaking_until + _TAIL_S
