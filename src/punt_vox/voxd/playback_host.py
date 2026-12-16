"""What the playback queue needs from the machine it plays on."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.voxd.pcm_device import OutputStreamFactory

__all__ = ["PlaybackHost"]


class PlaybackHost(Protocol):
    """The platform side of playback: the file player, its environment, the device.

    The queue owns ordering, the mutex and the result record; everything that
    depends on the operating system, its command-line tools or its audio
    devices comes through this interface, so the queue never imports them.
    """

    @property
    def output(self) -> OutputStreamFactory:
        """Return the factory that opens one PCM stream on the current device."""
        ...

    def player_command(self, path: Path) -> list[str]:
        """Return the argv that plays the audio file at *path*."""
        ...

    def environment(self) -> dict[str, str]:
        """Return the audio environment worth logging beside a playback."""
        ...

    async def duration(self, path: Path) -> float | None:  # None: not measurable.
        """Return the length of the audio file at *path* in seconds."""
        ...
