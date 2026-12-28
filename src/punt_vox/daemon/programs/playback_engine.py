"""``PlaybackEngine`` -- the audio process the program service plays through.

The service drives one engine for its whole life: it asks the engine for the
player the loop drives, reads the engine's standing fault into the status, and
runs the engine beside its loop. The daemon's composition root chooses the
engine, so the service never names the process that makes the sound.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.player_directory import PlayerDirectory

__all__ = ["PlaybackEngine"]


class PlaybackEngine(Protocol):
    """One audio process: the player over it, its fault, and its supervision."""

    def player(self, directory: PlayerDirectory) -> Player:
        """Return the player that plays the parts *directory* locates."""
        ...

    # None is the documented "healthy" contract.
    @property
    def fault(self) -> PlaybackFault | None:
        """Return the process's standing fault, or ``None`` when healthy."""
        ...

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Fire *changes* from now on whenever the process's fault changes."""
        ...

    async def run(self) -> None:
        """Keep the process up until cancelled."""
        ...

    def begin_stop(self) -> None:
        """Start no further process: the daemon is stopping."""
        ...
