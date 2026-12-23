"""Tell the caller's voice from the agent's own, heard again through the mic."""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.conversation_mode.audio_chunk import SAMPLE_RATE_HZ
from punt_vox.daemon.voice_call.echo_match import EchoMatch
from punt_vox.daemon.voice_call.spoken_words import SpokenWords, Utterance

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.voice_call.echo_watch import AbsorbReason
    from punt_vox.daemon.voice_call.reply_correction import ReplyCorrection

__all__ = ["EchoGuard"]

logger = logging.getLogger(__name__)

_WINDOW_S: Final = 4.0  # Transcription lags the audio it heard by this much.
_PENDING_S: Final = 2.0  # An echo's interruption follows it within this time.
_TAIL_S: Final = 1.0  # The room keeps ringing after the agent's last sample.
_REMEMBERED: Final = 4  # Utterances an echo can still belong to.
_ECHOES_BEFORE_NOTICE: Final = 3
_BYTES_PER_SECOND: Final = SAMPLE_RATE_HZ * 2  # S16LE mono
_CUT_MARKS: Final = ("...", "\u2026")  # How the provider ends a cut reply.
_NEVER: Final = float("-inf")


@final
class _Playback:
    """When the audio the speaker accepted so far finishes playing."""

    __slots__ = ("_until",)
    _until: float

    def __new__(cls) -> Self:
        """Start with nothing playing."""
        self = super().__new__(cls)
        self._until = _NEVER
        return self

    @property
    def until(self) -> float:
        """Return when the accepted audio ends, or a time long past."""
        return self._until

    def extend(self, now: float, pcm: bytes) -> None:
        """Add one accepted chunk, which plays after what is already queued."""
        self._until = max(self._until, now) + len(pcm) / _BYTES_PER_SECOND

    def cut(self) -> None:
        """Forget the queued audio: it was flushed."""
        self._until = _NEVER


@final
class _Loop:
    """Echoes counted since the caller last spoke; the third is a loop."""

    __slots__ = ("_count", "_is_due", "_is_found")
    _count: int
    _is_found: bool  # A loop was found and the caller has not spoken since.
    _is_due: bool  # A loop was found and the agent was not told yet.

    def __new__(cls) -> Self:
        """Start with no echoes counted."""
        self = super().__new__(cls)
        self._count, self._is_found, self._is_due = 0, False, False
        return self

    @property
    def is_found(self) -> bool:
        """Return whether a loop was found on this call."""
        return self._is_found

    @property
    def count_so_far(self) -> int:
        """Return the echoes counted since the caller last spoke."""
        return self._count

    def reset(self) -> None:
        """Note that the caller spoke: the echoes so far were not a loop.

        A loop already found is over too, so the caller is heard again and a
        later loop is found afresh.
        """
        self._count, self._is_found, self._is_due = 0, False, False

    def count(self) -> None:
        """Count a dropped echo; the third in a row is a loop, found once."""
        self._count += 1
        if self._count < _ECHOES_BEFORE_NOTICE or self._is_found:
            return
        self._is_found = self._is_due = True
        logger.info("Call echo loop: the agent heard itself %d times", self._count)

    def take_notice(self) -> bool:
        """Return True once after a loop was found."""
        due, self._is_due = self._is_due, False
        return due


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
        "_has_opening_audio",
        "_loop",
        "_match",
        "_pending_until",
        "_playback",
        "_said",
    )
    _clock: Callable[[], float]
    _playback: _Playback
    # Audio the speaker accepted that no reply's text claimed yet: the start of
    # a reply whose text is still to come.
    _has_opening_audio: bool
    _said: deque[Utterance]
    _match: EchoMatch  # How the last dropped echo matched.
    _loop: _Loop
    _pending_until: float  # Until when the last dropped echo absorbs an interruption.

    def __new__(
        cls,
        clock: Callable[[], float] = time.monotonic,
    ) -> Self:
        """Start a guard that has heard nobody; *clock* reads seconds."""
        self = super().__new__(cls)
        self._clock = clock
        self._playback = _Playback()
        self._has_opening_audio = False
        self._said = deque(maxlen=_REMEMBERED)
        self._pending_until = _NEVER
        self._match = EchoMatch(0, 0, 0.0, 0.0)
        self._loop = _Loop()
        return self

    @property
    def last_match(self) -> EchoMatch:
        """Return how the last dropped echo matched, in counts and a score."""
        return self._match

    @property
    def echoes(self) -> int:
        """Return the echoes dropped since the caller last spoke."""
        return self._loop.count_so_far

    def note_agent_text(self, text: str, response_id: str | None) -> None:
        """Remember what the agent said; a new response ends the last one's echo.

        An utterance can be matched only once the speaker has accepted some of
        its audio. Opening audio that arrived before its text is the
        utterance's own, so it is matchable at once and is remembered until
        that audio has played; audio still playing from an earlier reply is not.
        """
        now = self._clock()
        until = max(now, self._playback.until) + _WINDOW_S
        is_played = self._has_opening_audio and self._playback.until > now
        self._has_opening_audio = False
        self._said.append(
            Utterance(SpokenWords(text), until, response_id, now, is_played)
        )
        self._pending_until = _NEVER

    def note_correction(self, turn: ReplyCorrection) -> None:
        """Keep of the reply the correction names only what was played.

        A reply the provider named is found by its id; one it did not name is
        found by its words. A reply with nothing played is forgotten.
        """
        index = self._named(turn.response_id, turn.spoken_original())
        if index is not None:
            self._keep(index, turn.corrected)

    # None is the contract: the correction names no reply the guard remembers.
    def _named(self, response_id: str, original: SpokenWords) -> int | None:
        """Return the reply a correction names: by its id first, else by its words."""
        by_id = self._latest(lambda reply: reply.response_id == response_id)
        if by_id is not None:
            return by_id
        return self._latest(lambda reply: reply.is_named_by(original))

    # None is the contract: no remembered reply matches.
    def _latest(self, matches: Callable[[Utterance], bool]) -> int | None:
        """Return the index of the newest remembered reply that *matches*."""
        indices = range(len(self._said) - 1, -1, -1)
        return next((i for i in indices if matches(self._said[i])), None)

    def _keep(self, index: int, corrected: str) -> None:
        """Reduce the reply at *index* to the words of *corrected*."""
        kept = SpokenWords(corrected)
        if corrected.rstrip().endswith(_CUT_MARKS):
            # The cut may fall mid-word; a last word the reply spoke whole stays.
            kept = kept.without_partial_last(self._said[index].words)
        if kept:
            self._said[index] = self._said[index].cut_to(kept)
        else:
            del self._said[index]

    def note_audio(self, pcm: bytes) -> None:
        """Extend the time the agent is speaking by one accepted chunk of audio.

        The chunk belongs to the newest reply only while that reply is still
        being spoken: audio that starts after it finished, or after its
        window closed, opens the next reply, whose text is yet to come.
        """
        if not pcm:  # Nothing was accepted, so nothing was spoken.
            return
        now = self._clock()
        was_speaking = self._playback.until >= now
        self._playback.extend(now, pcm)
        if self._said and self._said[-1].accepts_audio(now, was_speaking=was_speaking):
            until = self._playback.until + _WINDOW_S
            self._said[-1] = self._said[-1].played_until(until)
        else:
            self._has_opening_audio = True

    def cut(self) -> None:
        """Note that the agent's playback was flushed: it is not speaking now."""
        self._playback.cut()

    def is_echo(self, transcript: str) -> bool:
        """Return whether *transcript* is an utterance of the agent heard again.

        An echo that is dropped arms the interruption that may follow it.
        """
        heard = SpokenWords(transcript)
        if not heard:
            return False
        now = self._clock()
        index = next(
            (i for i, s in enumerate(self._said) if s.is_echoed_by(heard, now)), None
        )
        if index is None:
            self._loop.reset()
            self._pending_until = _NEVER
            return False
        self._drop(heard, index, now)
        return True

    def take_notice(self) -> bool:
        """Return True once, when a loop was found and the agent must say so."""
        return self._loop.take_notice()

    # None is the contract: the interruption is the caller's own barge-in.
    def absorbs_interruption(self) -> AbsorbReason | None:
        """Return why an interruption is the agent's echo, or None for a barge-in."""
        is_paired = self._clock() <= self._pending_until
        self._pending_until = _NEVER
        if is_paired:  # It must not hide the next echo's interruption.
            return "paired"
        if self._said:  # The person cut in on the reply being spoken.
            self._said[-1] = self._said[-1].interrupted()
        return "muted" if self.is_muted() else None

    def is_muted(self) -> bool:
        """Return whether the caller is ignored: a loop was found, agent speaking."""
        return self._loop.is_found and self._clock() <= self._playback.until + _TAIL_S

    def lift_mute(self) -> None:
        """Hear the caller again: a person spoke, so the echoes were not a loop."""
        self._loop.reset()
        self._pending_until = _NEVER  # the echo's awaited interruption is moot

    def _drop(self, heard: SpokenWords, index: int, now: float) -> None:
        """Count a dropped echo; its interruption is awaited unless it came first.

        Only an echo of the newest reply awaits one: the interruption that
        follows belongs to the reply being spoken, and a late echo of an older
        reply must not hide the caller's barge-in on this one.
        """
        matched = self._said[index]
        if index == len(self._said) - 1 and not matched.is_interrupted:
            self._pending_until = now + _PENDING_S
        self._said[index] = matched.claimed()  # its interruption is paired now
        self._match = EchoMatch(
            len(heard),
            len(matched.words),
            heard.aligned(matched.words),
            matched.age(now),
        )
        self._loop.count()
