"""Protocols for providers that play speech without an intermediate file."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

    from punt_vox.core.types.audio import AudioRequest

__all__ = ["DirectPlayProvider", "DirectPlaySource", "KeyScope"]


@runtime_checkable
class DirectPlayProvider(Protocol):
    """Optional capability: synthesize and play in one step.

    Providers that can play to the default audio device without producing
    an intermediate file (espeak-ng, macOS say) implement this protocol.
    Cloud providers (ElevenLabs, OpenAI, Polly) deliberately do not, so
    their MP3 output keeps flowing through the cache and dedup pipeline.

    Callers use ``isinstance(provider, DirectPlayProvider)`` to test the
    capability at runtime; the protocol is ``@runtime_checkable``.
    """

    def play_directly(self, request: AudioRequest) -> int:
        """Synthesize and play, returning the subprocess exit code."""
        ...


@runtime_checkable
class DirectPlaySource(Protocol):
    """Optional capability: hand out a player that skips the intermediate file.

    The local providers (espeak-ng, macOS say) synthesize files for the cache
    path and also own the voices a direct player needs, so they build the
    player rather than expose those voices.
    """

    def direct_player(self) -> DirectPlayProvider:
        """Return a player that speaks straight to the default audio device."""
        ...


class KeyScope(Protocol):
    """The provider environment a direct play runs inside."""

    @property
    def injects(self) -> bool:
        """Return whether entering the scope changes the process environment."""
        ...

    def applied(self) -> AbstractContextManager[None]:
        """Return a context that holds the provider's key in the environment."""
        ...
