"""Keep the catalog in step with album folders a file sync renames, adds or removes.

The programs root may be synced across machines while the daemon runs, so a
folder the catalog recorded can be renamed (``<old-slug>-<id>`` becomes
``<new-slug>-<id>``), and folders can appear or vanish. The album id inside the
manifest is the stable identity; the folder name is only where it lives now.
"""

from __future__ import annotations

import fnmatch
import logging
from typing import TYPE_CHECKING, Final, Protocol, Self, final

from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from collections.abc import Collection, Container, Iterable, Mapping

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.store import PartStore, ProgramStore

__all__ = [
    "AlbumFolders",
    "AlbumHome",
    "CatalogRescan",
    "FolderStamps",
    "ManifestStamp",
]

logger = logging.getLogger(__name__)

# A sync that renames a folder as it is deleted is chased this many times.
_DELETE_ATTEMPTS: Final = 2

# A manifest's modification time, size and inode: a sync that writes, replaces
# or completes a manifest changes at least one, even within one clock tick.
type ManifestStamp = tuple[int, int, int]

# What the root holds: each folder's name with its manifest's stamp, or with the
# stamp of the plain album found there. None is a folder with neither: a sync made
# the folder first, or it is not an album, such as a sync tool's marker.
type FolderStamps = Mapping[str, ManifestStamp | None]


@final
class AlbumHome:
    """The folder one album lives in, followed by its id when a sync renames it.

    Playback reads an album without asking the catalog, so a renamed folder
    must be found from the album itself: a sync keeps the ``-<id>`` suffix, so
    one listing of the root names the candidates, and the manifest confirms.
    When two folders hold the album (a sync's conflict copy), the first by name
    wins, the same choice the store's scan makes.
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

    @staticmethod
    def named_for(folders: Iterable[str], album_id: AlbumId) -> list[str]:
        """Return the folders whose name ends in ``-<album_id>``, first choice first."""
        return sorted(fnmatch.filter(folders, f"*-{album_id}"))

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

    def settle(self, folders: Collection[str]) -> bool:
        """Stay in, or move to, one of ``folders``; ``False`` if none can be home.

        Reads no manifest, so it serves an album whose manifest is torn: its
        own folder if listed, else the first folder named for its id.
        """
        if self._locator in folders:
            return True
        if named := self.named_for(folders, self._album_id):
            self.move_to(named[0])
        return bool(named)

    def open(self) -> PartStore:
        """Open the album's folder, following it by id if a sync renamed it.

        Raises:
            AlbumNotFoundError: If no folder under the root holds this album.
            OSError: If a folder cannot be listed or its manifest read.
        """
        try:
            return self._open_own()
        except AlbumNotFoundError:
            if not (folders := self._renamed_folders()):
                raise
        return self._reopen(folders)

    def _open_own(self) -> PartStore:
        """Open the folder the album was last found in, if it is still its own.

        A folder that lost its manifest may hold a plain album now, and a plain
        album's folder may have been given a manifest.

        Raises:
            AlbumNotFoundError: If the folder holds no album, or another one.
            OSError: If its manifest cannot be read.
        """
        store = self._store.open(self._locator)
        if store.manifest().id != self._album_id:
            msg = f"folder {self._locator!r} holds another album now"
            raise AlbumNotFoundError(msg)
        return store

    def delete(self) -> None:
        """Delete every folder that holds the album, following a sync's renames.

        A folder holds the album when its manifest names the album's id,
        whatever the folder is called -- a sync's conflict copy such as
        ``night-a3f1c9 (conflicted copy)`` included. A folder whose manifest is
        missing, torn or unreadable holds it when it is the album's own folder
        or is named ``*-<id>``. A folder whose manifest reads cleanly and names
        another album is never deleted, whatever it is called.

        Deleting a folder that has just been renamed deletes nothing, so the
        album is looked for again after each pass; it is gone once no folder
        holds it.

        Raises:
            ValueError: If a folder still holds the album after every attempt.
            OSError: If the root cannot be listed or a folder deleted.
        """
        for _ in range(_DELETE_ATTEMPTS):
            if not self._swept():
                return
        if homes := self._homes():
            msg = f"album {self._album_id} is still in folder {homes[0]}"
            raise ValueError(f"{msg}; remove it again")

    def _swept(self) -> bool:
        """Delete every folder that holds the album; ``False`` if none did.

        Raises:
            OSError: If the root cannot be listed or a folder deleted.
        """
        homes = self._homes()
        for folder in homes:
            self._store.delete(folder)
        return bool(homes)

    def _homes(self) -> list[str]:
        """Return every folder under the root that holds the album, by name.

        Each folder's manifest is read once: see :meth:`delete` for which
        folders hold the album.

        Raises:
            OSError: If the root cannot be listed.
        """
        folders = self._store.manifest_stamps().keys()
        named = set(self.named_for(folders, self._album_id)) | {self._locator}
        return sorted(f for f in folders if self._holds(f, is_named=f in named))

    def _holds(self, folder: str, *, is_named: bool) -> bool:
        """Return whether ``folder`` holds the album.

        Its manifest decides when it reads cleanly; otherwise ``is_named``
        decides, so a copy caught torn mid-sync is the album only when the
        folder is its own or named for its id.
        """
        try:
            held = self._store.open(folder).manifest().id
        except (AlbumNotFoundError, OSError, ValueError):
            return is_named
        return held == self._album_id

    def _renamed_folders(self) -> list[str]:
        """Return the other folders whose name ends in this album's ``-<id>``."""
        others = set(self._store.manifest_stamps()) - {self._locator}
        return self.named_for(others, self._album_id)

    def _reopen(self, folders: list[str]) -> PartStore:
        """Move to the first of ``folders`` whose manifest carries the album's id.

        A folder that does not open -- its manifest torn, missing or unreadable
        -- is skipped, as the store's scan skips it. When none opens, the first
        read error is the answer: a renamed album caught unreadable is a fault
        to report, not an album that is gone.

        Raises:
            OSError: If no folder holds this album and one could not be read.
            ValueError: If no folder holds this album and one's manifest is torn.
            AlbumNotFoundError: If none of them holds this album.
        """
        unread: list[OSError | ValueError] = []
        for folder in folders:
            if (store := self._holding(folder, unread)) is not None:
                self.move_to(folder)
                return store
        if unread:
            raise unread[0]
        msg = f"no saved album {self._album_id} in the folders named for it"
        raise AlbumNotFoundError(msg)

    # None is the documented "this folder does not hold the album" answer.
    def _holding(
        self, folder: str, unread: list[OSError | ValueError]
    ) -> PartStore | None:
        """Return ``folder`` opened if its manifest carries this album's id.

        A manifest that cannot be read is added to ``unread`` and answers
        ``None``, as does a folder with no manifest or another album's.
        """
        try:
            store = self._store.open(folder)
        except AlbumNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            unread.append(exc)
            return None
        return store if store.manifest().id == self._album_id else None


class AlbumFolders(Protocol):
    """The album folders under the root, as a file sync may rename, add or remove."""

    def manifest_stamps(self) -> FolderStamps:
        """Return each folder under the root with its manifest's or plain album's stamp.

        One directory listing and one ``stat`` per folder, no manifest read,
        so it is cheap enough for every catalog query: a changed result is the
        sign that a sync moved, added, removed or rewrote something.

        Raises:
            OSError: If the root exists but cannot be listed.
        """
        ...

    def scan(self) -> tuple[Album, ...]:
        """Return every saved album, pairing each manifest with its locator."""
        ...


@final
class CatalogRescan:
    """Re-scan the albums only when a folder or a manifest under the root changed.

    Listing the root with each manifest's stamp runs before every catalog
    query; the full scan, which reads every manifest, runs only when that
    listing differs from the last one. A folder synced before its manifest, or
    a manifest caught torn, is scanned again when its manifest lands or is
    rewritten, because its stamp changes then.
    """

    __slots__ = ("_faulted", "_folders", "_seen")
    _folders: AlbumFolders
    _seen: FolderStamps | None  # None until the first look: always rescan then
    _faulted: bool  # whether the last listing of the root failed

    def __new__(cls, folders: AlbumFolders) -> Self:
        """Watch ``folders``; the first query re-scans them."""
        self = super().__new__(cls)
        self._folders = folders
        self._seen = None
        self._faulted = False
        return self

    def reconciled(
        self, index: dict[AlbumId, Album], making: Container[AlbumId]
    ) -> dict[AlbumId, Album]:
        """Return ``index`` brought in step with the folders on disk.

        ``index`` itself comes back when nothing changed. Otherwise a new index:
        an album found under a new folder keeps its entry, moved there; a new
        album is added; an album no folder holds any more is dropped. An album
        that did not scan -- a manifest caught mid-write -- keeps its entry
        while its own folder, or another folder named for its id, is there, so
        a torn read never drops it. A plain album has no manifest to tear, so it
        goes as soon as it does not scan. Every known entry stays the same object, so
        a playing selection that holds one follows the move too. An album whose
        id is in ``making`` is skipped: it is filed when its creation ends.
        """
        try:
            stamps = self._folders.manifest_stamps()
            if stamps == self._seen:
                self._recovered()
                return index
            scanned = self._scanned(making)
        except OSError as exc:
            # The catalog keeps answering from what it knows; the next query
            # looks again, so a passing fault heals without a restart.
            self._failed(exc)
            return index
        self._recovered()
        self._seen = stamps
        return self._merged(index, scanned, stamps)

    def _merged(
        self,
        index: dict[AlbumId, Album],
        scanned: dict[AlbumId, Album],
        stamps: FolderStamps,
    ) -> dict[AlbumId, Album]:
        """Return the scanned albums, each known one followed, plus the torn reads.

        ``index`` itself comes back when the albums it holds are the same.
        """
        homes = set(stamps) - {album.locator for album in scanned.values()}
        merged = self._unscanned(index, scanned, homes) | {
            album_id: self._followed(index.get(album_id), album)
            for album_id, album in scanned.items()
        }
        return index if merged == index else merged

    def _recovered(self) -> None:
        """Note that the catalog is in step with the folders again, once.

        Runs only after a look that left the catalog current -- an unchanged
        listing, or a listing and a scan that both succeeded -- so a scan that
        still fails once the root lists again is not reported as healed.
        """
        if self._faulted:
            logger.info("the album folders can be rescanned again")
        self._faulted = False

    def _scanned(self, making: Container[AlbumId]) -> dict[AlbumId, Album]:
        """Return every saved album by id, less those a creation is still making.

        Raises:
            OSError: If the root cannot be read.
        """
        return {
            album.id: album for album in self._folders.scan() if album.id not in making
        }

    def _failed(self, exc: OSError) -> None:
        """Warn when the root first cannot be listed or scanned; then stay quiet."""
        if not self._faulted:
            logger.warning("cannot rescan the album folders: %s", exc)
        self._faulted = True

    @staticmethod
    def _unscanned(
        index: dict[AlbumId, Album],
        scanned: dict[AlbumId, Album],
        homes: Collection[str],
    ) -> dict[AlbumId, Album]:
        """Return the known albums that did not scan but whose folder remains.

        ``homes`` are the folders no scanned album lives in. One whose own
        folder is gone settles in the first of them named for its id.
        """
        return {
            album_id: album
            for album_id, album in index.items()
            if album_id not in scanned and not album.is_plain and album.settle(homes)
        }

    @staticmethod
    def _followed(known: Album | None, scanned: Album) -> Album:
        """Return the known entry updated to the scanned folder and manifest.

        ``known`` is ``None`` for an album the catalog has not seen yet.
        """
        if known is None:
            return scanned
        known.follow(scanned)
        return known
