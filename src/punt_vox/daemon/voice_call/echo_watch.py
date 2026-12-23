"""What a call asks of whatever tells the caller's voice from the agent's."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.echo_match import EchoMatch
    from punt_vox.daemon.voice_call.reply_correction import ReplyCorrection

__all__ = ["AbsorbReason", "EchoWatch"]

# Why an interruption was the agent's echo: it followed a dropped echo
# transcript, or the loop mute was ignoring the caller.
type AbsorbReason = Literal["paired", "muted"]


class EchoWatch(Protocol):
    """Watch the agent's voice come back through the caller's microphone."""

    @property
    def last_match(self) -> EchoMatch:
        """Return how the last dropped echo matched."""
        ...

    @property
    def echoes(self) -> int:
        """Return the echoes dropped since the caller last spoke."""
        ...

    def note_agent_text(self, text: str, response_id: str | None) -> None:
        """Remember what the agent said; a new response ends the last one's echo."""
        ...

    def note_correction(self, turn: ReplyCorrection) -> None:
        """Keep of a reply only what was played before it was cut."""
        ...

    def note_audio(self, pcm: bytes) -> None:
        """Note one accepted chunk of the agent's audio."""
        ...

    def cut(self) -> None:
        """Note that the agent's playback was flushed."""
        ...

    def is_echo(self, transcript: str) -> bool:
        """Return whether *transcript* is the agent's voice heard again."""
        ...

    def take_notice(self) -> bool:
        """Return True once, when a loop was found and the agent must say so."""
        ...

    # None is the contract: the interruption is the caller's own barge-in.
    def absorbs_interruption(self) -> AbsorbReason | None:
        """Return why an interruption is the agent's echo, or None for a barge-in."""
        ...

    def is_muted(self) -> bool:
        """Return whether the caller is ignored now."""
        ...

    def lift_mute(self) -> None:
        """Hear the caller again: a person was heard speaking over the mute."""
        ...
