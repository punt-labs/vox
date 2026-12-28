"""What a player shows of an album: its tracks' details, and a cover."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.track_details import TrackDetails

__all__ = ["AlbumDetails"]


@final
@dataclass(frozen=True, slots=True)
class AlbumDetails:
    """The finished tracks of one album in playing order, and each one's cover.

    ``covers`` runs beside ``tracks``; ``None`` marks a track without a cover.
    """

    tracks: tuple[TrackDetails, ...] = ()
    covers: tuple[Path | None, ...] = ()

    def cover_of(self, position: int | None) -> Path | None:
        """Return the cover to show while the track at 1-based ``position`` plays.

        That track's own, else the first one on the album; ``None`` when the album
        has no cover. ``position`` is ``None`` when no track of the album is current.
        """
        own = self.covers[position - 1 : position] if position else ()
        return next((cover for cover in (*own, *self.covers) if cover), None)
