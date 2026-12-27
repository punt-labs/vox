"""What the daemon's creations said about one album, taken at one instant."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.service import ProgramService
    from punt_vox.daemon.programs.types import AlbumListRow

__all__ = ["CreationOverlay"]


@final
class CreationOverlay:
    """The creation state of one album, read in one go on the loop.

    A list row pairs a manifest read, made off the loop, with two overlays: one
    taken before the read and one after. Both are needed. A creation records a
    track and only then releases it, so an album idle in the overlay taken
    before the read has every track in the manifest read that follows. But a
    creation can also begin, or end, while the manifest is read.

    The album is making if it was making at either look, or if what the
    creations remember about it changed between them (a track left unmade or
    recovered): its manifest count may then predate that change. The tracks
    left unmade and the tracks unrecorded are the later look's, because a retry
    that recorded a track before the read already counts it in the manifest.
    A creation that begins and ends between the looks without leaving or
    clearing anything is not seen; the next listing is complete. Creations
    forgetting an album's bookkeeping between the looks cannot misreport it:
    that happens only for an album removed from the catalog, and the reader
    skips an album that is no longer current.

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
        self._making = service.creator.held(locator) > 0
        self._unmade = service.creator.unmade(locator)
        self._unrecorded = [t.describe() for t in service.creator.unrecorded(locator)]
        return self

    def apply(self, row: AlbumListRow, earlier: CreationOverlay) -> None:
        """Fill the creation fields of ``row``; ``self`` is the later look."""
        row["making"] = self._is_making_since(earlier)
        row["unmade"] = len(self._unmade)
        # No unmade track is the healthy state, not a missing value.
        row["last_unmade"] = max(self._unmade.items(), default=(0, None))[1]
        row["unrecorded"] = list(self._unrecorded)

    def _is_making_since(self, earlier: CreationOverlay) -> bool:
        """Return whether the album was making at either look or changed between."""
        then = (earlier._unmade, earlier._unrecorded)
        changed = then != (self._unmade, self._unrecorded)
        return any((self._making, earlier._making, changed))
