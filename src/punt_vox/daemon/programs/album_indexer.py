"""Keep each album's manifest an index of the MP3s in its folder."""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, Self, final

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, TagQuery
from punt_vox.daemon.programs.folder_tracks import (
    REFRESH_SECONDS,
    UNPROMPTED,
    FolderTracks,
    tracks_in,
)

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_manifest import AlbumManifest
    from punt_vox.daemon.programs.catalog import Catalog
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.store import PartStore

__all__ = ["AlbumIndexer", "IndexStore"]

logger = logging.getLogger(__name__)

# How vox names an album's folder.
_VOX_FOLDER: Final = re.compile(r".*-[0-9a-f]{6}")


class IndexStore(Protocol):
    """Where the album folders are, and how their manifests are read and saved."""

    @property
    def root(self) -> Path:
        """Return the folder that holds the album folders."""
        ...

    def open(self, directory: str) -> PartStore:
        """Return an album's parts, read from its manifest."""
        ...

    def save(self, directory: str, manifest: AlbumManifest) -> None:
        """Write the manifest of the album in ``directory``."""
        ...


@final
@dataclass(frozen=True, slots=True)
class _Used:
    """The names and ids no new album may take, grown as albums are indexed."""

    names: set[str]
    ids: set[AlbumId]

    def first(self, folder: str) -> AlbumManifest:
        """Return the empty first manifest of a copied-in folder."""
        album_id = AlbumId.mint(self.ids)
        self.ids.add(album_id)
        draft = ManifestDraft(album_id, AlbumTags("", "", folder), UNPROMPTED)
        return draft.stamped(datetime.now(UTC))


@final
class AlbumIndexer:
    """Index a folder again when the number of MP3s in it has changed.

    Folders are counted and tags read on a worker thread. The result is merged into
    the manifest as it is then, and saved, in one step on the event loop, as a
    creation records a track.
    """

    __slots__ = ("_catalog", "_changes", "_faults", "_store")
    _catalog: Catalog
    _store: IndexStore
    _changes: ChangeSignal
    _faults: set[str]  # what was logged already, so each is logged once

    def __new__(
        cls, catalog: Catalog, store: IndexStore, changes: ChangeSignal
    ) -> Self:
        """Index the folders of ``store`` for ``catalog``; ``changes`` redraws."""
        self = super().__new__(cls)
        self._catalog = catalog
        self._store = store
        self._changes = changes
        self._faults = set()
        return self

    async def run(self) -> None:
        """Refresh every index now and at each interval, until cancelled."""
        while True:
            await self.refresh()
            await asyncio.sleep(REFRESH_SECONDS)

    async def refresh(self) -> None:
        """Index each folder whose number of MP3s differs from its last index."""
        albums = self._catalog.by_tags(TagQuery())
        known = {album.locator: album.manifest for album in albums}
        try:
            stale = await asyncio.to_thread(self._stale, known)
        except OSError as exc:
            self._fault(f"cannot look for new music: {exc}")
            return
        if not stale:
            return
        # Taken once, not per folder: a query after each save would make the
        # catalog read every manifest again for every folder.
        used = _Used(
            set(self._catalog.reserved_names()), {album.id for album in albums}
        )
        indexed = [await self._index(folder, paths, used) for folder, paths in stale]
        if any(indexed):
            self._changes.emit()

    def _stale(self, known: dict[str, AlbumManifest]) -> list[tuple[Path, list[Path]]]:
        """Return the folders to index, each with its MP3s.

        Raises:
            OSError: If the root cannot be listed.
        """
        folders = [
            folder
            for folder in self._folders()
            if folder.name in known or self._is_unindexed(folder)
        ]
        found = [(f, self._changed(f, known.get(f.name))) for f in folders]
        return [(folder, paths) for folder, paths in found if paths is not None]

    def _folders(self) -> list[Path]:
        """Return the folders in the root; links to folders are left out."""
        root = self._store.root
        if not root.is_dir():
            return []
        with os.scandir(root) as entries:
            return [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)]

    # None: the catalog holds no album in this folder.
    def _changed(self, folder: Path, known: AlbumManifest | None) -> list[Path] | None:
        """Return the MP3s of ``folder`` if their number is not the one in ``known``."""
        parts = known.parts if known else ()
        indexed = known.mp3_count if known else 0
        try:
            paths = tracks_in(folder, {part.file for part in parts})
        except OSError as exc:
            self._fault(f"cannot read the music folder {folder.name!r}: {exc}")
            return None
        return None if len(paths) == indexed else paths

    @staticmethod
    def _is_unindexed(folder: Path) -> bool:
        """Return whether a folder the catalog holds no album in may get an index.

        One with a manifest is torn, or its album is still being made. One vox named
        waits for the manifest a sync has yet to bring.
        """
        has_manifest = (folder / "manifest.json").exists()
        return not has_manifest and not _VOX_FOLDER.fullmatch(folder.name)

    async def _index(self, folder: Path, paths: list[Path], used: _Used) -> bool:
        """Read the folder's tags, then save its index; return whether it was saved."""
        try:
            tracks = await asyncio.to_thread(FolderTracks.read, folder, paths)
            for name, reason in tracks.skipped.items():
                self._fault(f"skipping {f'{folder.name}/{name}'!r}: {reason}")
            return self._save(tracks, used)
        except (OSError, ValueError, LookupError) as exc:
            self._fault(f"cannot index the music folder {folder.name!r}: {exc}")
            return False

    def _save(self, tracks: FolderTracks, used: _Used) -> bool:
        """Merge ``tracks`` into the folder's manifest as it is now, and save it.

        A folder with no manifest and no readable MP3 is not an album, so nothing
        is saved.

        Raises:
            OSError: If the manifest cannot be read or written.
            ValueError: If the manifest is damaged.
            AlbumNotFoundError: If the album was removed meanwhile.
        """
        folder = tracks.folder.name
        if (tracks.folder / "manifest.json").exists():
            known = self._store.open(folder).manifest()
            used.names.discard(known.tags.name or "")
        elif tracks.files:
            known = used.first(folder)
        else:
            return False
        indexed = tracks.index(known, used.names)
        used.names.add(indexed.tags.name or "")
        self._store.save(folder, indexed)
        return True

    def _fault(self, fault: str) -> None:
        """Log ``fault`` the first time it is met."""
        if fault not in self._faults:
            self._faults.add(fault)
            logger.warning("music: %s", fault)
