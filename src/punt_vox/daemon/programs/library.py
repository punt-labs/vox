"""Find, export and delete saved albums, apart from playback.

:class:`MusicLibrary` shares the one live :class:`Catalog` with
:class:`ProgramService`, so an album it deletes vanishes from ``list`` and
``play`` at once.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.part_location import PartLocation

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album, Catalog

__all__ = ["MusicLibrary"]


@final
class MusicLibrary:
    """Describe, resolve, and remove catalog albums (never the Program)."""

    __slots__ = ("_catalog", "_root")

    _catalog: Catalog
    _root: Path

    def __new__(cls, catalog: Catalog, root: Path) -> Self:
        """Create a library of ``catalog``, whose album folders are in ``root``."""
        self = super().__new__(cls)
        self._catalog = catalog
        self._root = root
        return self

    def album_dir(self, album: Album) -> Path:
        """Return the directory that holds *album*'s manifest and parts."""
        return self._root / album.locator

    def locate_part(self, album_id: AlbumId, part_name: str) -> PartLocation:
        """Return where the catalog album keeps *part_name*, still unchecked.

        The album directory comes from the catalog and is trusted; *part_name*
        comes from the caller, so whoever opens the file checks that it stays
        inside the directory and is a regular file.

        Raises:
            ValueError: If the catalog holds no such album.
        """
        return PartLocation(self._root / self.album(album_id).locator, part_name)

    def remove(self, album_id: AlbumId) -> None:
        """Delete a catalog album: its folder, every part, and its catalog entry.

        The caller first stops whatever still uses the album
        (:meth:`ProgramService.release`).

        Raises:
            ValueError: If the catalog holds no such album, or a sync kept
                moving its folder while it was being removed.
            OSError: If the root cannot be listed or the folder deleted.
        """
        self.album(album_id).delete()
        self._catalog.remove(album_id)

    def named(self, ref: str) -> Album:
        """Return the catalog album ``ref`` names, by id or by name.

        Raises:
            ValueError: If the catalog holds no such album.
        """
        return self._catalog.named(ref)

    def album(self, album_id: AlbumId) -> Album:
        """Return the catalog album for ``album_id`` or raise the clean not-found.

        Raises:
            ValueError: If the catalog holds no such album.
        """
        return self._catalog.require(album_id)
