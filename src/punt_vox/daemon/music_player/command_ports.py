"""The write-side daemon seam the receive leg drives, and the combined seam.

The player's *read* seam lives in :mod:`ports` (:class:`PlayerService`: status +
catalog). This module adds the *write* seam a click needs -- :class:`PlayerCommands`
(play an album or a track of it, or work the transport) -- and :class:`ProgramSeam`,
the union of the two that the composition root types its one ``ProgramService`` as.
It hands
the same object to the read-only player and the write-only subscription, and mypy sees
each half structurally.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from punt_vox.daemon.music_player.ports import PlayerService

if TYPE_CHECKING:
    from punt_vox.core.types.programs import Format, PlaybackSettings, SettingChange
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.selection import TrackChoice

__all__ = ["PlayerCommands", "ProgramSeam"]


@runtime_checkable
class PlayerCommands(Protocol):
    """The write seam an inbound event applies: play and the transport."""

    # object: a click ignores the reply; the daemon returns the album it plays.
    # A track of None starts the album at its first one.
    def replay_album(
        self, album_id: AlbumId, track: TrackChoice | None = None
    ) -> object:
        """Play the saved album named by ``album_id``, starting at ``track``."""
        ...

    def advance(self) -> bool:
        """Admit a forward step if the queue tail projects an active source.

        Return False otherwise. Admission does not confirm cursor movement.
        """
        ...

    def prev(self) -> bool:
        """Admit a backward step if the queue tail projects an active source.

        Return False otherwise. Admission does not confirm cursor movement.
        """
        ...

    def pause(self) -> bool:
        """Suspend the active source in place, or return False when off."""
        ...

    def resume(self) -> bool:
        """Continue a suspended source, or return False when off."""
        ...

    def skip_back(self) -> bool:
        """Move ten seconds back in the playing track, or return False when off."""
        ...

    def skip_forward(self) -> bool:
        """Move ten seconds on in the playing track, or return False when off."""
        ...

    def playback_settings(self, kind: Format) -> PlaybackSettings:
        """Return how programs of *kind* are played, whether or not one plays."""
        ...

    def set_shuffle(self, kind: Format, *, on: bool) -> SettingChange:
        """Turn shuffle on or off for programs of *kind*."""
        ...

    def set_repeat(self, kind: Format, *, on: bool) -> SettingChange:
        """Turn repeat on or off for programs of *kind*."""
        ...

    def set_speed(self, kind: Format, speed: float) -> SettingChange:
        """Play programs of *kind* at *speed* from now on."""
        ...


@runtime_checkable
class ProgramSeam(PlayerService, PlayerCommands, Protocol):
    """The full daemon seam: the read side (:class:`PlayerService`) plus commands."""
