"""Keep the catalog in step with album folders a file sync renames, adds or removes.

The programs root may be synced across machines while the daemon runs, so a
folder the catalog recorded can be renamed (``<old-slug>-<id>`` becomes
``<new-slug>-<id>``), and folders can appear or vanish. The album id inside the
manifest is the stable identity; the folder name is only where it lives now.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol, Self, final

if TYPE_CHECKING:
    from punt_vox.voxd.programs.album_id import AlbumId
    from punt_vox.voxd.programs.catalog import Album

__all__ = ["AlbumFolders", "CatalogRescan"]

logger = logging.getLogger(__name__)


class AlbumFolders(Protocol):
    """The album folders under the root, as a file sync may rename, add or remove."""

    def folder_names(self) -> frozenset[str]:
        """Return the name of every folder under the root, without opening any.

        Cheap enough to call on every catalog query: a changed set is the sign
        that the folders moved since the catalog last looked.

        Raises:
            OSError: If the root exists but cannot be listed.
        """
        ...

    def scan(self) -> tuple[Album, ...]:
        """Return every saved album, pairing each manifest with its locator."""
        ...


@final
class CatalogRescan:
    """Re-scan the albums only when the set of folder names has changed.

    Listing the root is one directory read, so it runs before every catalog
    query; the full scan, which reads every manifest, runs only when a folder
    name appeared or disappeared since the last look.
    """

    __slots__ = ("_folders", "_seen")
    _folders: AlbumFolders
    _seen: frozenset[str]  # the folder names the catalog last matched

    def __new__(cls, folders: AlbumFolders, seen: frozenset[str]) -> Self:
        """Watch ``folders``; ``seen`` names the folders the catalog matches now."""
        self = super().__new__(cls)
        self._folders = folders
        self._seen = seen
        return self

    def reconciled(self, index: dict[AlbumId, Album]) -> dict[AlbumId, Album]:
        """Return ``index`` brought in step with the folders on disk.

        ``index`` itself comes back when no folder name changed. Otherwise a new
        index: an album found under a new folder name replaces its stale entry,
        a new album is added, and an album whose folder is gone is dropped. An
        album whose folder is still there but did not scan -- a manifest caught
        mid-write by the sync -- keeps its entry, so a torn read never drops it.
        Entries that did not move stay the same objects, so a listing or a
        selection holding one still recognises it.
        """
        try:
            names = self._folders.folder_names()
            if names == self._seen:
                return index
            scanned = {album.id: album for album in self._folders.scan()}
        except OSError as exc:
            # The catalog keeps answering from what it knows; the next query
            # looks again, so a passing fault heals without a restart.
            logger.warning("cannot rescan the album folders: %s", exc)
            return index
        self._seen = names
        kept = {
            album_id: album
            for album_id, album in index.items()
            if album_id not in scanned and album.locator in names
        }
        return kept | {
            album_id: self._unmoved(index.get(album_id), album)
            for album_id, album in scanned.items()
        }

    @staticmethod
    def _unmoved(known: Album | None, scanned: Album) -> Album:
        """Return the known entry when it still names the scanned folder.

        ``known`` is ``None`` for an album the catalog has not seen yet.
        """
        if known is not None and known.locator == scanned.locator:
            return known
        return scanned
