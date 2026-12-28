"""``PlaybackEngine`` -- the audio process the program service plays through.

The service drives one engine for its whole life: it asks the engine for the
player the loop drives, reads the engine's standing fault and position into the
status, and runs the engine beside its loop. The daemon's composition root chooses the
engine, so the service never names the process that makes the sound.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.core.types.programs.playback_position import PlaybackPosition
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.part import Part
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

    # None is the documented "nothing is known" contract.
    def position_for(self, part: Part | None) -> PlaybackPosition | None:
        """Return how far into *part* playback is, without waiting for the process.

        ``None`` unless the process has *part* loaded and has said where it is.
        """
        ...

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Fire *changes* whenever the fault changes, or the position does.

        The clock alone moving the position on is not such a change.
        """
        ...

    async def run(self) -> None:
        """Keep the process up until cancelled."""
        ...

    def begin_stop(self) -> None:
        """Start no further process: the daemon is stopping."""
        ...
