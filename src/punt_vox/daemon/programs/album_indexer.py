"""Keep each album's manifest an index of the MP3s in its folder."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import traceback
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, Self, final

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags
from punt_vox.daemon.programs.folder_tracks import (
    REFRESH_SECONDS,
    UNPROMPTED,
    FolderTracks,
    are_settled,
    track_number,
    tracks_in,
)

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_manifest import AlbumManifest
    from punt_vox.daemon.programs.catalog import Catalog
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrack
    from punt_vox.daemon.programs.store import PartStore

__all__ = ["AlbumIndexer", "IndexStore"]

logger = logging.getLogger(__name__)

_MANIFEST: Final = "manifest.json"
# How vox names an album's folder.
_VOX_FOLDER: Final = re.compile(r".*-[0-9a-f]{6}")

# Where a fault of no single folder is logged; no folder can have this name.
_ROOT: Final = "/"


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


class UnrecordedTracks(Protocol):
    """The tracks creations could not write to an album's manifest."""

    def unrecorded(self, album_id: AlbumId) -> tuple[UnrecordedTrack, ...]:
        """Return those of the album ``album_id``."""
        ...


@final
@dataclass(frozen=True, slots=True)
class _Round:
    """The albums as a round begins, and the names and ids no new album may take.

    Taken once, not per folder: a query after each save would make the catalog read
    every manifest again for every folder.
    """

    albums: dict[str, AlbumManifest]  # by folder name
    lost: dict[str, frozenset[str]]  # the files a creation is yet to record
    names: set[str]
    ids: set[AlbumId]

    @classmethod
    def begin(cls, catalog: Catalog, creations: UnrecordedTracks) -> Self:
        """Take what the catalog and the creations hold; call this on the loop."""
        found = {album.locator: album for album in catalog.albums()}
        return cls(
            {folder: album.manifest for folder, album in found.items()},
            {
                folder: frozenset(t.entry.file for t in creations.unrecorded(album.id))
                for folder, album in found.items()
            },
            set(catalog.reserved_names()),
            {album.id for album in found.values()},
        )

    def other_homes(self, folder: Path, album_id: AlbumId) -> list[str]:
        """Return the other folders the album was listed in that hold a manifest.

        A link beside its folder is that same folder, so neither is another. The
        manifest may be a different album's by now, if that took the folder's name.
        """
        homes = {
            name: folder.with_name(name) / _MANIFEST
            for name, album in self.albums.items()
            if album.id == album_id
        }
        return [
            name
            for name, manifest in homes.items()
            if manifest.exists() and not manifest.samefile(folder / _MANIFEST)
        ]

    def copied(self, folder: str, original: AlbumManifest) -> AlbumManifest:
        """Return the manifest of ``folder``, copied with the one of ``original``.

        An album no prompt made is named after its folder, as a new one is.
        """
        is_made = original.prompt_fingerprint != UNPROMPTED
        tags = original.tags if is_made else replace(original.tags, name=folder)
        return original.copied(self._mint(), tags.made_unique(self.names))

    def _mint(self) -> AlbumId:
        """Return an id no album has, and keep it from the next one."""
        album_id = AlbumId.mint(self.ids)
        self.ids.add(album_id)
        return album_id

    def first(self, folder: str) -> AlbumManifest:
        """Return the empty first manifest of a copied-in folder."""
        draft = ManifestDraft(self._mint(), AlbumTags("", "", folder), UNPROMPTED)
        return draft.stamped(datetime.now(UTC))


@final
@dataclass(frozen=True, slots=True)
class _Stale:
    """A folder to index, and its MP3s."""

    folder: Path
    paths: list[Path]
    is_new: bool  # whether it holds no listed album yet
    is_copy: bool = False  # whether its manifest is that of an album listed elsewhere


@final
class AlbumIndexer:
    """Index a folder again when the number of MP3s in it has changed.

    Folders are counted and tags read on a worker thread. The result is merged into
    the manifest as it is then, and saved, in one step on the event loop, as a
    creation records a track.
    """

    __slots__ = (
        "_catalog",
        "_changes",
        "_creations",
        "_logged",
        "_store",
        "_unsettled",
    )
    _catalog: Catalog
    _store: IndexStore
    _changes: ChangeSignal
    _creations: UnrecordedTracks
    # By folder, or _ROOT: what a fault befell -> the reason last logged for it.
    _logged: dict[str, dict[str, str]]
    _unsettled: set[Path]  # folders to read once more when their files are whole

    def __new__(
        cls,
        catalog: Catalog,
        store: IndexStore,
        changes: ChangeSignal,
        creations: UnrecordedTracks,
    ) -> Self:
        """Index the folders of ``store`` for ``catalog``; ``changes`` redraws."""
        self = super().__new__(cls)
        self._catalog = catalog
        self._store = store
        self._changes = changes
        self._creations = creations
        self._logged = {}
        self._unsettled = set()
        return self

    async def run(self) -> None:
        """Refresh every index now and at each interval, until cancelled.

        A round that fails is logged, and the next one runs as usual.
        """
        while True:
            try:
                await self.refresh()
                self._logged.get(_ROOT, {}).pop("round", None)
            except Exception as exc:  # PY-EH-6 task boundary: the job must outlive it
                # The place, not the message: that may differ in every round.
                place = traceback.extract_tb(exc.__traceback__)[-1]
                if self._is_news(_ROOT, "round", f"{type(exc)} {place}"):
                    logger.exception("music: looking for new music failed")
            await asyncio.sleep(REFRESH_SECONDS)

    async def refresh(self) -> None:
        """Index each folder whose number of MP3s differs from its last index."""
        begun = _Round.begin(self._catalog, self._creations)
        try:
            stale = await asyncio.to_thread(self._stale, begun)
        except OSError as exc:
            self._log_once(_ROOT, f"cannot look for new music: {exc}")
            return
        indexed = [await self._index(folder, begun) for folder in stale]
        if any(indexed):
            self._changes.emit()

    def _stale(self, begun: _Round) -> list[_Stale]:
        """Return the folders to index.

        Raises:
            OSError: If the root cannot be listed.
        """
        folders = self._folders()
        # A new folder of the same name is to have its faults logged again.
        for gone in self._logged.keys() - {_ROOT, *(f.name for f in folders)}:
            del self._logged[gone]
        found = [self._look(folder, begun) for folder in folders]
        return [stale for stale in found if stale is not None]

    def _folders(self) -> list[Path]:
        """Return the folders in the root; links to folders are left out."""
        root = self._store.root
        if not root.is_dir():
            return []
        with os.scandir(root) as entries:
            return [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)]

    # None: there is nothing to index.
    def _look(self, folder: Path, begun: _Round) -> _Stale | None:
        """Return ``folder`` if it is to be indexed; log one that cannot be read."""
        try:
            return (
                self._look_new(folder, begun)
                if folder.name not in begun.albums
                else self._recount(folder, begun)
            )
        except OSError as exc:
            self._log_once(
                folder.name, f"cannot read the music folder {folder.name!r}: {exc}"
            )
            return None

    def _recount(self, folder: Path, begun: _Round) -> _Stale | None:
        """Return the folder if its number of MP3s is not the one last indexed.

        So is one last read while a listed file was unsettled, once all have settled.
        A track its creation could not record is left out: the creation keeps its
        prompt, and records it when it is asked for the album again.
        """
        known, lost = begun.albums[folder.name], begun.lost[folder.name]
        listed = {part.identity for part in known.ready_parts()}
        paths = [p for p in tracks_in(folder, listed) if p.name not in lost]
        is_due = folder in self._unsettled and are_settled(paths)
        if len(paths) == known.mp3_count and not is_due:
            return None
        return _Stale(folder, paths, is_new=False)

    def _look_new(self, folder: Path, begun: _Round) -> _Stale | None:
        """Return a folder that holds no listed album, if it is to become one.

        One with a manifest is a copy of an album; or it is torn, or its album is
        still being made, and is left alone.
        """
        paths = tracks_in(folder, ())
        if (folder / _MANIFEST).exists():
            is_copy = self._holds_copy(folder, begun)
            return _Stale(folder, paths, is_new=True, is_copy=True) if is_copy else None
        if not paths or self._is_waiting(folder, paths):
            return None
        return _Stale(folder, paths, is_new=True)

    def _holds_copy(self, folder: Path, begun: _Round) -> bool:
        """Return whether the folder's manifest is that of an album listed elsewhere."""
        try:
            album_id = self._store.open(folder.name).manifest().id
        except (ValueError, LookupError):
            return False  # torn, or gone meanwhile: the catalog logs a torn one
        return self._is_copy(folder, album_id, begun)

    def _is_copy(self, folder: Path, album_id: AlbumId, begun: _Round) -> bool:
        """Return whether another folder the album was listed in still holds it."""
        homes = begun.other_homes(folder, album_id)
        return any(self._holds(home, album_id) for home in homes)

    def _holds(self, folder: str, album_id: AlbumId) -> bool:
        """Return whether the folder's manifest is certainly the album's.

        One that cannot be read may be another album's that took a renamed folder's
        name. A new id cannot be taken back, so it waits for a round that can tell.
        """
        try:
            return self._store.open(folder).manifest().id == album_id
        except OSError as exc:
            self._log_once(
                folder,
                f"cannot read the manifest of {folder!r}, "
                f"so a copy of it is not listed yet: {exc}",
            )
            return False
        except (ValueError, LookupError):
            return False  # torn, or gone meanwhile: the catalog logs a torn one

    def _is_waiting(self, folder: Path, paths: list[Path]) -> bool:
        """Return whether the folder's manifest is yet to come, brought by a sync.

        So it is with a folder that vox named and that holds a track vox named.
        """
        waits = _VOX_FOLDER.fullmatch(folder.name) is not None and any(
            track_number(path.name) for path in paths
        )
        if waits:
            self._log_once(folder.name, f"waiting for the manifest of {folder.name!r}")
        return waits

    async def _index(self, stale: _Stale, begun: _Round) -> bool:
        """Read the folder's tags, then save its index; return whether it was saved."""
        name = stale.folder.name
        try:
            tracks = await asyncio.to_thread(
                FolderTracks.read, stale.folder, stale.paths
            )
            for file, reason in (tracks.broken | tracks.unread).items():
                self._log_once(name, f"skipping {f'{name}/{file}'!r}: {reason}")
            known = self._current(stale, tracks, begun)
            is_saved = known is not None and self._save(stale, tracks, known, begun)
            self._unsettled.discard(stale.folder)
            if not tracks.is_settled:
                self._unsettled.add(stale.folder)
            self._logged.get(name, {}).pop("index", None)
            return is_saved
        except (OSError, ValueError, LookupError) as exc:
            self._log_unindexed(stale, exc)
            return False

    # None: there is no album to save.
    def _current(
        self, stale: _Stale, tracks: FolderTracks, begun: _Round
    ) -> AlbumManifest | None:
        """Return the folder's manifest as it is now, or the first one of a new album.

        A folder with no readable MP3 is not an album. One that went while it was
        read, or whose manifest did, is an album removed meanwhile. A copy whose
        original went or became unreadable meanwhile is not known to be one now.

        Raises:
            OSError: If the manifest cannot be read.
            ValueError: If the manifest is damaged.
            AlbumNotFoundError: If the manifest goes as it is read.
        """
        folder = stale.folder
        if (folder / _MANIFEST).exists():
            return self._saved(stale, begun)
        is_album = stale.is_new and bool(tracks.files) and folder.is_dir()
        return begun.first(folder.name) if is_album else None

    # None: a copy whose original can no longer be found is left to the next round.
    def _saved(self, stale: _Stale, begun: _Round) -> AlbumManifest | None:
        """Return the folder's manifest; that of a copy with its own id and name."""
        folder = stale.folder
        saved = self._store.open(folder.name).manifest()
        if stale.is_new and self._is_copy(folder, saved.id, begun):
            return begun.copied(folder.name, saved)
        if stale.is_copy:
            return None
        begun.names.discard(saved.tags.name or "")
        return saved

    def _save(
        self,
        stale: _Stale,
        tracks: FolderTracks,
        known: AlbumManifest,
        begun: _Round,
    ) -> bool:
        """Save ``known`` in step with ``tracks``; return whether that changed it.

        Raises:
            OSError: If the manifest cannot be written.
        """
        indexed = tracks.index(known, begun.names)
        begun.names.add(indexed.tags.name or "")
        if indexed == known and not stale.is_new:
            return False
        folder = tracks.folder.name
        self._store.save(folder, indexed)
        if stale.is_copy:
            logger.info(
                "music: the copy in %r is now an album of its own, %r",
                folder,
                indexed.tags.name,
            )
        return True

    def _log_unindexed(self, stale: _Stale, fault: Exception) -> None:
        """Log why a folder has no new index, unless that was logged last for it."""
        # An OSError names its file, which has another random name at each save.
        system = fault.strerror if isinstance(fault, OSError) else None
        reason = system or str(fault)
        effect = (
            "its album is not listed" if stale.is_new else "its album is out of date"
        )
        name = stale.folder.name
        if self._is_news(name, "index", reason):
            logger.warning(
                "music: cannot index the folder %r, so %s: %s", name, effect, reason
            )

    def _log_once(self, folder: str, fault: str) -> None:
        """Log ``fault`` the first time it is met while ``folder`` is there."""
        if self._is_news(folder, fault, fault):
            logger.warning("music: %s", fault)

    def _is_news(self, folder: str, subject: str, reason: str) -> bool:
        """Return whether ``reason`` is not the one last logged for ``subject``."""
        logged = self._logged.setdefault(folder, {})
        is_news = logged.get(subject) != reason
        logged[subject] = reason
        return is_news
