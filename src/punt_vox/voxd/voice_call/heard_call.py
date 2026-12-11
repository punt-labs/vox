"""What the call heard: the exchange, with the agent's own echo kept out of it."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.voice_agent.events import AgentResponse
from punt_vox.voxd.voice_call.echo_guard import EchoGuard
from punt_vox.voxd.voice_call.transcript import CallTranscript

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.voxd.voice_agent.events import (
        AgentResponseCorrection,
        Audio,
        UserTranscript,
    )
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

    __slots__ = ("_echo", "_transcript")
    _transcript: CallTranscript
    _echo: EchoGuard

    def __new__(cls, clock: Callable[[], float] = time.monotonic) -> Self:
        """Start a call that has heard nothing; *clock* reads seconds."""
        self = super().__new__(cls)
        self._transcript, self._echo = CallTranscript(), EchoGuard(clock)
        return self

    def turns(self) -> list[Turn]:
        """Return every turn of the exchange, oldest first."""
        return self._transcript.turns()

    async def play(self, speaker: AgentSpeaker, audio: Audio) -> None:
        """Play a chunk of the agent's voice; only audio that plays is speaking."""
        if await speaker.play(audio):
            self._echo.note_audio(audio.pcm)

    async def interrupt(self, speaker: AgentSpeaker, event_id: int) -> None:
        """Cut the agent's reply, unless the interruption is the agent's own echo."""
        if self._echo.absorbs_interruption():
            return
        await speaker.interrupt(event_id)
        self._echo.cut()

    def is_muted(self) -> bool:
        """Return whether the caller's audio is ignored now."""
        return self._echo.is_muted()

    def hear_caller(self, turn: UserTranscript) -> bool:
        """Record a caller turn; return False when it was the agent's echo."""
        if self._echo.is_echo(turn.text):
            return False
        self._transcript.record(turn)
        return True

    def hear_agent(self, turn: AgentResponse | AgentResponseCorrection) -> None:
        """Record the agent's turn; a cut reply's unplayed text is forgotten."""
        self._transcript.record(turn)
        if isinstance(turn, AgentResponse):
            self._echo.note_agent_text(turn.text)
        else:
            self._echo.note_correction(turn.original_text, turn.corrected_text)

    def take_notice(self) -> bool:
        """Return True once, when an echo loop was found and the agent must say so."""
        return self._echo.take_notice()
