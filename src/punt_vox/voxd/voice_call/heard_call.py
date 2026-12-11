"""What the call heard: the exchange, with the agent's own echo kept out of it."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.voice_call.caller_voice import CallerVoice
from punt_vox.voxd.voice_call.echo_guard import EchoGuard
from punt_vox.voxd.voice_call.no_echo_watch import NoEchoWatch
from punt_vox.voxd.voice_call.transcript import CallTranscript

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.voxd.voice_agent.events import (
        AgentResponse,
        AgentResponseCorrection,
        Audio,
        UserTranscript,
    )
    from punt_vox.voxd.voice_call.contracts import CallInput
    from punt_vox.voxd.voice_call.echo_match import EchoMatch
    from punt_vox.voxd.voice_call.echo_watch import AbsorbReason, EchoWatch
    from punt_vox.voxd.voice_call.speaker import AgentSpeaker
    from punt_vox.voxd.voice_call.transcript import Turn

__all__ = ["HeardCall"]


@final
class HeardCall:
    """Keep the call's transcript and tell the caller's voice from the agent's.

    The microphone also hears the agent. A transcript that is the agent's own
    voice is not a caller turn, so it never reaches the transcript, and the
    interruption it provokes cuts nothing.
    """

    __slots__ = ("_echo", "_is_flushed", "_transcript", "_voice")
    _transcript: CallTranscript
    _echo: EchoWatch
    _voice: CallerVoice
    _is_flushed: bool  # Whether the speaker discarded the current reply's audio.

    def __new__(cls, echo: EchoWatch) -> Self:
        """Start a call that has heard nothing, watched for echo by *echo*."""
        self = super().__new__(cls)
        self._transcript, self._echo, self._is_flushed = CallTranscript(), echo, False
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
        self._is_flushed = True
        return None

    def is_muted(self) -> bool:
        """Return whether the caller's audio is ignored now."""
        return self._echo.is_muted()

    def admits(self, pcm: bytes) -> bool:
        """Return whether a chunk of caller audio goes to the agent.

        While a loop mutes the caller the agent hears nothing, so it could never
        produce the transcript that ends the mute. A person who talks over it is
        heard: sustained loud audio lifts the mute, and is forwarded.
        """
        muted = self._echo.is_muted()
        if self._voice.talks_over(pcm, muted=muted):
            self._echo.lift_mute()
            return True
        return not muted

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
        self._is_flushed = False

    def hear_correction(self, turn: AgentResponseCorrection) -> None:
        """Apply a cut reply's correction, once the speaker really flushed.

        The provider corrects a reply to what it spoke before the cut, but
        audio the speaker still holds plays out whole, so the person heard the
        full text: neither the report nor the echo matcher drops its tail.
        """
        if not self._is_flushed:
            return
        self._transcript.record(turn)
        self._echo.note_correction(
            turn.response_id, turn.original_text, turn.corrected_text
        )

    def take_notice(self) -> bool:
        """Return True once, when an echo loop was found and the agent must say so."""
        return self._echo.take_notice()
