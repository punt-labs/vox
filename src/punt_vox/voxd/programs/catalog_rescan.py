"""Keep the catalog in step with album folders a file sync renames, adds or removes.

The programs root may be synced across machines while the daemon runs, so a
folder the catalog recorded can be renamed (``<old-slug>-<id>`` becomes
``<new-slug>-<id>``), and folders can appear or vanish. The album id inside the
manifest is the stable identity; the folder name is only where it lives now.
"""

from __future__ import annotations

import fnmatch
import logging
from typing import TYPE_CHECKING, Protocol, Self, final, runtime_checkable

from punt_vox.voxd.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from punt_vox.voxd.programs.album_id import AlbumId
    from punt_vox.voxd.programs.catalog import Album
    from punt_vox.voxd.programs.store import PartStore, ProgramStore

__all__ = ["AlbumFolders", "AlbumHome", "CatalogRescan"]

logger = logging.getLogger(__name__)


@final
class AlbumHome:
    """The folder one album lives in, followed by its id when a sync renames it.

    Playback reads an album without asking the catalog, so a renamed folder
    must be found from the album itself: a sync keeps the ``-<id>`` suffix, so
    one listing of the root names the candidates, and the manifest confirms.
    """

    __slots__ = ("_album_id", "_locator", "_store")
    _store: ProgramStore
    _locator: str
    _album_id: AlbumId

    def __new__(cls, store: ProgramStore, locator: str, album_id: AlbumId) -> Self:
        """Place album ``album_id`` in folder ``locator`` of ``store``."""
        self = super().__new__(cls)
        self._store = store
        self._locator = locator
        self._album_id = album_id
        return self

    @property
    def album_id(self) -> AlbumId:
        """Return the id of the album that lives here."""
        return self._album_id

    @property
    def locator(self) -> str:
        """Return the folder the album was last found in."""
        return self._locator

    def move_to(self, locator: str) -> None:
        """Record that the album now lives in folder ``locator``."""
        self._locator = locator

    def open(self) -> PartStore:
        """Open the album's folder, following it by id if a sync renamed it.

        Raises:
            AlbumNotFoundError: If no folder under the root holds this album.
            OSError: If a folder cannot be listed or its manifest read.
        """
        try:
            return self._store.open(self._locator)
        except AlbumNotFoundError:
            if not (folders := self._renamed_folders()):
                raise
        return self._reopen(sorted(folders))

    def _renamed_folders(self) -> frozenset[str]:
        """Return the other folders whose name ends in this album's ``-<id>``.

        A store that cannot list its folders has none to offer.
        """
        if not isinstance(self._store, AlbumFolders):
            return frozenset()
        others = self._store.folder_names() - {self._locator}
        return frozenset(fnmatch.filter(others, f"*-{self._album_id}"))

    def _reopen(self, folders: list[str]) -> PartStore:
        """Move to the first of ``folders`` whose manifest carries the album's id.

        Raises:
            AlbumNotFoundError: If none of them holds this album.
        """
        for folder in folders:
            store = self._store.open(folder)
            if store.manifest().id == self._album_id:
                self.move_to(folder)
                return store
        msg = f"no saved album {self._album_id} in the folders named for it"
        raise AlbumNotFoundError(msg)


@runtime_checkable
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
        index: an album found under a new folder name keeps its entry, moved to
        the new folder; a new album is added; an album whose folder is gone is
        dropped. An album whose folder is still there but did not scan -- a
        manifest caught mid-write by the sync -- keeps its entry, so a torn read
        never drops it. Every known entry stays the same object, so a playing
        selection that holds one follows the move too.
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
        return self._merged(index, scanned)

    def _merged(
        self, index: dict[AlbumId, Album], scanned: dict[AlbumId, Album]
    ) -> dict[AlbumId, Album]:
        """Return the scanned albums, each known one followed, plus the torn reads."""
        unscanned = {
            album_id: album
            for album_id, album in index.items()
            if album_id not in scanned
        }
        return self._still_there(unscanned) | {
            album_id: self._followed(index.get(album_id), album)
            for album_id, album in scanned.items()
        }

    def _still_there(self, unscanned: dict[AlbumId, Album]) -> dict[AlbumId, Album]:
        """Return the known albums that did not scan but whose folder remains."""
        return {
            album_id: album
            for album_id, album in unscanned.items()
            if album.locator in self._seen
        }

    @staticmethod
    def _followed(known: Album | None, scanned: Album) -> Album:
        """Return the known entry moved to the scanned folder, else the scan.

        ``known`` is ``None`` for an album the catalog has not seen yet.
        """
        if known is None:
            return scanned
        known.move_to(scanned.locator)
        return known
