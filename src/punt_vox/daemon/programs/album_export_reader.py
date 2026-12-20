"""Read an export manifest without blocking the catalog's event loop."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, final

from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.programs.album_contents import AlbumContents
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.library import MusicLibrary

__all__ = ["AlbumExportReader"]


@final
class AlbumExportReader:
    """Coordinate the live disk read with the event-loop-owned catalog."""

    __slots__ = ()

    @classmethod
    async def export(cls, library: MusicLibrary, album_id: AlbumId) -> AlbumContents:
        """Return a catalog album's on-disk name and parts, resolved by id.

        The id is a catalog key, never a path; each part is contained in the
        album directory, so a corrupt manifest entry cannot stat outside it.
        Missing part files are listed, so surviving parts stay exportable.

        Raises:
            ValueError: If the album is missing or a part path is unsafe.
            OSError: If the manifest or part files cannot be read.
            AlbumNotFoundError: If a catalogued manifest disappeared out of band.
        """
        album = library.album(album_id)
        root = ContainmentRoot.for_album(library.album_dir(album))
        return await cls.read(album, root, library.album)

    @classmethod
    async def read(
        cls,
        album: Album,
        root: ContainmentRoot,
        require_album: Callable[[AlbumId], Album],
    ) -> AlbumContents:
        """Read off-loop, then reject an album removed while the worker ran.

        A vanished manifest for an album still in the catalog remains a fault.
        """
        try:
            contents = await asyncio.to_thread(AlbumContents.from_album, album, root)
        except AlbumNotFoundError:
            cls._require_current(album, require_album)
            raise
        cls._require_current(album, require_album)
        return contents

    @staticmethod
    def _require_current(
        album: Album, require_album: Callable[[AlbumId], Album]
    ) -> None:
        if require_album(album.id) is not album:
            raise ValueError(f"no album named {album.id.value!r}")
