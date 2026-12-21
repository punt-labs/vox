"""What the call heard: the exchange, with the agent's own echo kept out of it."""

from __future__ import annotations

import time
from collections import deque
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.voice_call.caller_voice import CallerVoice
from punt_vox.daemon.voice_call.echo_guard import EchoGuard
from punt_vox.daemon.voice_call.no_echo_watch import NoEchoWatch
from punt_vox.daemon.voice_call.reply_correction import ReplyCorrection
from punt_vox.daemon.voice_call.spoken_words import SpokenWords
from punt_vox.daemon.voice_call.transcript import CallTranscript

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.voice_agent.events import (
        AgentResponse,
        AgentResponseCorrection,
        Audio,
        UserTranscript,
    )
    from punt_vox.daemon.voice_call.contracts import CallInput
    from punt_vox.daemon.voice_call.echo_match import EchoMatch
    from punt_vox.daemon.voice_call.echo_watch import AbsorbReason, EchoWatch
    from punt_vox.daemon.voice_call.speaker import AgentSpeaker
    from punt_vox.daemon.voice_call.transcript import Turn

__all__ = ["HeardCall"]

_REMEMBERED: Final = 8  # Cut replies whose correction can still arrive.


@final
class HeardCall:
    """Keep the call's transcript and tell the caller's voice from the agent's.

    The microphone also hears the agent. A transcript that is the agent's own
    voice is not a caller turn, so it never reaches the transcript, and the
    interruption it provokes cuts nothing.

    Known limit, by design: a cut reply's correction carries the text the
    provider says was actually spoken, and the call trusts it. If the provider
    stops the stream partway and its correction says otherwise, the transcript
    and the echo matcher follow the correction, not the audio.
    """

    __slots__ = ("_echo", "_flushed", "_queued", "_transcript", "_voice")
    _transcript: CallTranscript
    _echo: EchoWatch
    _voice: CallerVoice
    _queued: deque[AgentResponse]  # Replies the speaker may still hold audio of.
    _flushed: deque[AgentResponse]  # Replies whose queued audio it discarded.

    def __new__(cls, echo: EchoWatch) -> Self:
        """Start a call that has heard nothing, watched for echo by *echo*."""
        self = super().__new__(cls)
        self._transcript, self._echo = CallTranscript(), echo
        self._queued = deque(maxlen=_REMEMBERED)
        self._flushed = deque(maxlen=_REMEMBERED)
        self._voice = CallerVoice()
        return self

    @classmethod
    def for_input(
        cls, audio: CallInput, clock: Callable[[], float] = time.monotonic
    ) -> Self:
        """Watch for echo only when *audio* can hear the speaker."""
        return cls(EchoGuard(clock) if audio.is_microphone else NoEchoWatch())

    def turns(self) -> list[Turn]:
        """Return every turn of the exchange, oldest first."""
        return self._transcript.turns()

    @property
    def last_match(self) -> EchoMatch:
        """Return how the last dropped echo matched."""
        return self._echo.last_match

    @property
    def echoes(self) -> int:
        """Return the echoes dropped since the caller last spoke."""
        return self._echo.echoes

    async def play(self, speaker: AgentSpeaker, audio: Audio) -> None:
        """Play a chunk of the agent's voice; only audio that plays is speaking."""
        if await speaker.play(audio):
            self._echo.note_audio(audio.pcm)

    # None is the contract: the reply was cut, nothing was absorbed.
    async def interrupt(
        self, speaker: AgentSpeaker, event_id: int
    ) -> AbsorbReason | None:
        """Cut the agent's reply; return why not, when the agent's own echo did it."""
        if reason := self._echo.absorbs_interruption():
            return reason
        await speaker.interrupt(event_id)
        self._echo.cut()
        self._flushed.extend(self._queued)  # a flush drops all that was queued
        self._queued.clear()
        return None

    def is_muted(self) -> bool:
        """Return whether the caller's audio is ignored now."""
        return self._echo.is_muted()

    def admits(self, pcm: bytes) -> tuple[bytes, ...]:
        """Return the chunks of caller audio that go to the agent now.

        While a loop mutes the caller the agent hears nothing, so it could never
        produce the transcript that ends the mute. A person who talks over it is
        heard: sustained loud audio lifts the mute and is forwarded whole, the
        chunks that proved it first.
        """
        muted = self._echo.is_muted()
        return self._voiced(pcm, muted=muted) or self._unmuted(pcm, muted=muted)

    def _voiced(self, pcm: bytes, *, muted: bool) -> tuple[bytes, ...]:
        """Return the speech over the mute, lifting the mute once it is proven."""
        if voiced := self._voice.talks_over(pcm, muted=muted):
            self._echo.lift_mute()
        return voiced

    @staticmethod
    def _unmuted(pcm: bytes, *, muted: bool) -> tuple[bytes, ...]:
        """Return the chunk to forward when nothing holds it back."""
        return () if muted else (pcm,)

    def hear_caller(self, turn: UserTranscript) -> bool:
        """Record a caller turn; return False when it was the agent's echo."""
        if self._echo.is_echo(turn.text):
            return False
        self._transcript.record(turn)
        return True

    def hear_agent(self, turn: AgentResponse) -> None:
        """Record what the agent said; it is what an echo is matched against."""
        self._transcript.record(turn)
        self._echo.note_agent_text(turn.text, turn.response_id)
        self._queued.append(turn)

    def hear_correction(self, turn: AgentResponseCorrection) -> None:
        """Apply a cut reply's correction, once the speaker really flushed.

        The provider corrects a reply to what it spoke before the cut, but
        audio the speaker still holds plays out whole, so the person heard the
        full text: neither the report nor the echo matcher drops its tail.
        """
        if not self._was_flushed(turn):
            return
        self._transcript.record(turn)
        self._echo.note_correction(
            ReplyCorrection(turn.response_id, turn.original_text, turn.corrected_text)
        )

    def take_notice(self) -> bool:
        """Return True once, when an echo loop was found and the agent must say so."""
        return self._echo.take_notice()

    def _was_flushed(self, turn: AgentResponseCorrection) -> bool:
        """Return whether the speaker discarded the reply a correction names."""
        original = SpokenWords(turn.original_text)
        return any(
            self._names(reply, turn.response_id, original) for reply in self._flushed
        )

    @staticmethod
    def _names(reply: AgentResponse, response_id: str, original: SpokenWords) -> bool:
        """Return whether a correction names *reply*: by id, else by its words."""
        if reply.response_id is None:
            return SpokenWords(reply.text) == original
        return reply.response_id == response_id
