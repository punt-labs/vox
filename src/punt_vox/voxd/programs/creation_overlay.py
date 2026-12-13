"""What the daemon's creations said about one album, taken at one instant."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.voxd.programs.catalog import Album
    from punt_vox.voxd.programs.service import ProgramService
    from punt_vox.voxd.programs.types import AlbumListRow

__all__ = ["CreationOverlay"]


@final
class CreationOverlay:
    """The creation fields of one album's list row, read in one go on the loop.

    The overlay is taken before the manifest is read, never after. A creation
    records a track and only then releases it, so an album the overlay reports
    as not being made has every track in the manifest read that follows. Taken
    after the read, the overlay could report an idle album beside a track count
    that predates the creation's last tracks.

    ``unmade`` counts only what a creation of this daemon left unmade: an album
    made any other way (``music new``) has none, and a track that finishes is
    never counted unmade.
    """

    __slots__ = ("_making", "_unmade", "_unrecorded")
    _making: bool
    _unmade: dict[int, str]
    _unrecorded: list[str]

    def __new__(cls, service: ProgramService, album: Album) -> Self:
        """Read ``album``'s creation state from ``service``; call on the loop."""
        self = super().__new__(cls)
        locator = album.locator
        self._making = service.held(locator) > 0
        self._unmade = service.unmade(locator)
        self._unrecorded = [t.describe() for t in service.unrecorded(locator)]
        return self

    def apply(self, row: AlbumListRow) -> None:
        """Fill the creation fields of ``row``."""
        row["making"] = self._making
        row["unmade"] = len(self._unmade)
        row["last_unmade"] = self._unmade[max(self._unmade)] if self._unmade else None
        row["unrecorded"] = list(self._unrecorded)
