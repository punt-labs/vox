"""The watch for a caller whose audio cannot carry the agent's voice."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_call.echo_match import EchoMatch

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.echo_watch import AbsorbReason
    from punt_vox.daemon.voice_call.reply_correction import ReplyCorrection

__all__ = ["NoEchoWatch"]


@final
class NoEchoWatch:
    """Watch nothing: a script, or a headset, never carries the agent's voice."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Return a watch with nothing to see."""
        return super().__new__(cls)

    @property
    def last_match(self) -> EchoMatch:
        """Return an empty match: nothing is ever an echo."""
        return EchoMatch(0, 0, 0.0, 0.0)

    @property
    def echoes(self) -> int:
        """Return 0: nothing is ever an echo."""
        return 0

    def note_agent_text(self, text: str, response_id: str | None) -> None:
        """Ignore what the agent said."""

    def note_correction(self, turn: ReplyCorrection) -> None:
        """Ignore a cut reply."""

    def note_audio(self, pcm: bytes) -> None:
        """Ignore the agent's audio."""

    def cut(self) -> None:
        """Ignore a flush."""

    def is_echo(self, transcript: str) -> bool:
        """Return False: every transcript is the caller's."""
        del transcript
        return False

    def take_notice(self) -> bool:
        """Return False: there is no loop to name."""
        return False

    def absorbs_interruption(self) -> AbsorbReason | None:
        """Return None: every interruption is the caller's."""
        return None

    def is_muted(self) -> bool:
        """Return False: the caller is always heard."""
        return False

    def lift_mute(self) -> None:
        """Ignore the request: the caller was never muted."""
