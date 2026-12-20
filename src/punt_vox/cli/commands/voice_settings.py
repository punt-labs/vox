"""The settings a voice listing starts from, as a structural contract."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

__all__ = ["VoiceSettings"]


@runtime_checkable
class VoiceSettings(Protocol):
    """The provider, model and voice a voice listing reads from the config.

    Structural so the resolved on-disk config satisfies it without the command
    layer importing the adapter that reads it.
    """

    @property
    def provider(self) -> str | None:
        """Return the active provider name, or ``None`` when unset."""
        ...

    @property
    def model(self) -> str | None:
        """Return the active model name, or ``None`` when unset."""
        ...

    @property
    def voice(self) -> str | None:
        """Return the active voice name, or ``None`` when unset."""
        ...
