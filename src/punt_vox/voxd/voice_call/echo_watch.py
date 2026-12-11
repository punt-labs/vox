"""What a call asks of whatever tells the caller's voice from the agent's."""

from __future__ import annotations

from typing import Protocol, Self, final

from punt_vox.voxd.voice_call.echo_match import EchoMatch

__all__ = ["EchoWatch", "NoEchoWatch"]


class EchoWatch(Protocol):
    """Watch the agent's voice come back through the caller's microphone."""

    @property
    def last_match(self) -> EchoMatch:
        """Return how the last dropped echo matched."""
        ...

    def note_agent_text(self, text: str, response_id: str | None) -> None:
        """Remember what the agent said; a new response ends the last one's echo."""
        ...

    def note_correction(self, response_id: str, original: str, corrected: str) -> None:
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

    def absorbs_interruption(self) -> bool:
        """Return whether an interruption is the agent's echo."""
        ...

    def is_muted(self) -> bool:
        """Return whether the caller is ignored now."""
        ...


@final
class NoEchoWatch:
    """Watch nothing: a scripted caller's audio never carries the agent's voice."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Return a watch with nothing to see."""
        return super().__new__(cls)

    @property
    def last_match(self) -> EchoMatch:
        """Return an empty match: nothing is ever an echo."""
        return EchoMatch(0, 0, 0.0, 0.0)

    def note_agent_text(self, text: str, response_id: str | None) -> None:
        """Ignore what the agent said."""

    def note_correction(self, response_id: str, original: str, corrected: str) -> None:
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

    def absorbs_interruption(self) -> bool:
        """Return False: every interruption is the caller's."""
        return False

    def is_muted(self) -> bool:
        """Return False: the caller is always heard."""
        return False
