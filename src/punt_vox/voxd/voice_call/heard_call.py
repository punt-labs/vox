"""What the call heard: the exchange, with the agent's own echo kept out of it."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.voice_agent.events import AgentResponse
from punt_vox.voxd.voice_call.echo_guard import EchoGuard
from punt_vox.voxd.voice_call.transcript import CallTranscript

if TYPE_CHECKING:
    from punt_vox.voxd.voice_agent.events import (
        AgentResponseCorrection,
        UserTranscript,
    )
    from punt_vox.voxd.voice_call.transcript import Turn

__all__ = ["HeardCall"]

logger = logging.getLogger(__name__)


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

    def __new__(cls) -> Self:
        """Start a call that has heard nothing."""
        self = super().__new__(cls)
        self._transcript, self._echo = CallTranscript(), EchoGuard()
        return self

    def turns(self) -> list[Turn]:
        """Return every turn of the exchange, oldest first."""
        return self._transcript.turns()

    def note_audio(self, pcm: bytes) -> None:
        """Note a chunk of the agent's voice playing."""
        self._echo.note_audio(pcm)

    def is_muted(self) -> bool:
        """Return whether the caller's audio is ignored now."""
        return self._echo.is_muted()

    def hear_caller(self, turn: UserTranscript) -> bool:
        """Record a caller turn; return False when it was the agent's echo."""
        if self._echo.is_echo(turn.text):
            return False
        self._transcript.record(turn)
        return True

    def hear_agent(self, turn: AgentResponse | AgentResponseCorrection) -> bool:
        """Record the agent's turn; return True when it must say it hears itself."""
        self._transcript.record(turn)
        return isinstance(turn, AgentResponse) and self._echo.note_agent_text(turn.text)

    def is_barge_in(self) -> bool:
        """Return whether an interruption is the caller's, not the agent's echo."""
        return not self._echo.absorbs_interruption()
