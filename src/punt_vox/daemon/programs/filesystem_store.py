"""Filesystem implementations of the album persistence protocols.

These are the *only* modules that touch the disk for album data: all ``pathlib``
access, directory globbing, and atomic manifest writes live here. Each album is a
``<slug>-<id>`` directory under a shared root, holding a ``manifest.json`` (UTF-8)
and its ``NNN.mp3`` Part files. Manifest writes are atomic and fsynced (temp file
+ ``os.replace``) so a crash mid-write never leaves a torn manifest. This is the
seam that dereferences an opaque locator to a ``Path``.

A folder of MP3s with no manifest is an album too, read by :class:`PlainFolders`
and never written to.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.path_status import PathStatus
from punt_vox.daemon.programs.album_manifest import AlbumManifest, ManifestDraft
from punt_vox.daemon.programs.album_manifest_file import AlbumManifestFile
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.catalog_rescan import AlbumHome
from punt_vox.daemon.programs.plain_folders import PlainFolders

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog_rescan import ManifestStamp
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.store import PartStore

__all__ = ["FilesystemPartStore", "FilesystemProgramStore"]

logger = logging.getLogger(__name__)

_MANIFEST_NAME = "manifest.json"
# What a client supplies when it names an album: one bare directory segment.
# The label heads every structural rejection so it reads in the caller's terms.
_LOCATOR_LABEL = "album locator"


@final
class FilesystemPartStore:
    """One album directory: its ``manifest.json`` and ``NNN.mp3`` Part files."""

    __slots__ = ("_directory", "_manifest")
    _directory: Path
    _manifest: AlbumManifest

    def __new__(cls, directory: Path, manifest: AlbumManifest) -> Self:
        """Create a filesystem part store."""
        self = super().__new__(cls)
        self._directory = directory
        self._manifest = manifest
        return self

    @property
    def directory(self) -> Path:
        """Return the album directory this store backs."""
        return self._directory

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the ready Parts, ordered by intrinsic index."""
        return self._manifest.ready_parts()

    def next_index(self) -> int:
        """Return the 1-based index the next recorded Part will take."""
        return self._manifest.next_index()

    def write_target(self, index: int) -> Path:
        """Return the ``NNN.mp3`` audio path for a new Part at ``index``."""
        return self._directory / f"{index:03d}.mp3"

    def manifest(self) -> AlbumManifest:
        """Return the current manifest."""
        return self._manifest

    def prepare(self) -> None:
        """Ensure the album directory exists before a write."""
        self._directory.mkdir(parents=True, exist_ok=True)

    def record(self, entry: PartEntry) -> None:
        """Append ``entry`` to the manifest on disk, then to this store's copy.

        The manifest is read from disk first, so a second store over the same
        album -- a later creation -- never writes over entries this one did not
        see. The in-memory copy changes only after the save succeeds, so a
        failed write leaves no entry that exists only in memory.

        Raises:
            AlbumNotFoundError: If the album's manifest has gone.
            OSError: If the manifest cannot be read or written.
        """
        saved = AlbumManifestFile(self._directory / _MANIFEST_NAME).read_saved()
        updated = AlbumManifest.from_json(saved).with_part(entry)
        AtomicFile(self._directory / _MANIFEST_NAME).replace(updated.to_json())
        self._manifest = updated

    def save_manifest(self) -> None:
        """Write the current manifest atomically via :class:`AtomicFile`."""
        self.prepare()
        AtomicFile(self._directory / _MANIFEST_NAME).replace(self._manifest.to_json())


@final
class AlbumCopies:
    """Choose one folder per album id when a sync leaves a conflict copy.

    The first folder named for the id wins -- the choice :class:`AlbumHome`
    makes when it follows a renamed album -- so the catalog and playback
    agree. Each conflict is logged once, though every scan finds it again.
    """

    __slots__ = ("_logged",)
    _logged: set[frozenset[str]]  # the sets of folders already reported

    def __new__(cls) -> Self:
        """Create a chooser that has reported no conflict."""
        self = super().__new__(cls)
        self._logged = set()
        return self

    def distinct(self, albums: Iterable[Album]) -> tuple[Album, ...]:
        """Return one copy of each album, in the order the albums came.

        Each set of folders holding one album is logged at ERROR the first
        time a scan finds it.
        """
        groups = self._grouped(albums)
        news = {f for f in map(self._folders, groups) if len(f) > 1} - self._logged
        self._logged |= news
        for folders in news:
            logger.error(
                "one album is in more than one folder (%s); using the first"
                " named for its id",
                ", ".join(sorted(folders)),
            )
        return tuple(map(self._preferred, groups))

    @staticmethod
    def _grouped(albums: Iterable[Album]) -> list[list[Album]]:
        """Return the albums grouped by id, in the order each id first came."""
        copies: dict[AlbumId, list[Album]] = defaultdict(list)
        for album in albums:
            copies[album.id].append(album)
        return list(copies.values())

    @staticmethod
    def _folders(copies: list[Album]) -> frozenset[str]:
        """Return the folders the copies of one album live in."""
        return frozenset(album.locator for album in copies)

    @staticmethod
    def _preferred(copies: list[Album]) -> Album:
        """Return the copy in the first folder named for the id, else the first."""
        by_folder = {album.locator: album for album in copies}
        named = AlbumHome.named_for(by_folder, copies[0].id)
        return by_folder[(named or sorted(by_folder))[0]]


@final
class FilesystemProgramStore:
    """The set of albums under one root directory (``~/Music/vox``)."""

    __slots__ = ("_copies", "_plain", "_root")
    _root: Path
    _copies: AlbumCopies
    _plain: PlainFolders

    def __new__(cls, root: Path, clock: Callable[[], float] = time.time) -> Self:
        """Create a store over ``root``; ``clock`` tells when a folder last changed."""
        self = super().__new__(cls)
        self._root = root
        self._plain = PlainFolders(root, clock)
        self._copies = AlbumCopies()
        return self

    @property
    def root(self) -> Path:
        """Return the programs root directory."""
        return self._root

    def scan(self) -> tuple[Album, ...]:
        """Return every saved album, in per-album isolation.

        The one startup disk walk. Each ``*/manifest.json`` is scanned alone, so a
        single escaping or corrupt directory is skipped without
        aborting the walk -- one torn file can never brick the catalog or daemon.
        A missing root is an empty catalog; a root that exists but cannot be read
        raises, so an access fault surfaces at startup rather than masquerading as
        an empty music library. Each album id is returned once, however many
        folders hold it.

        The plain albums are those of the last :meth:`look`; before the first one
        there are none.

        Raises:
            OSError: If the store exists but cannot be enumerated.
        """
        if not PathStatus.of(self._root).is_directory:
            return ()
        scanned = map(self._scan_one, sorted(self._root.glob(f"*/{_MANIFEST_NAME}")))
        saved = [album for album in scanned if album is not None]
        return self._copies.distinct([*saved, *self._plain_albums()])

    def look(self) -> None:
        """Read the folders of MP3s with no manifest that are new or have changed.

        It reads tags, so it blocks on the disk; never call it on the event loop.
        """
        self._plain.look()

    def look_soon(self) -> None:
        """Start a :meth:`look` on its own thread, unless one runs or ran just now."""
        self._plain.look_soon()

    def _plain_albums(self) -> list[Album]:
        """Return the plain albums whose folder is there and still has no manifest."""
        return [
            Album(plain.manifest, folder, self)
            for folder, plain in sorted(self._plain.albums.items())
            if (self._root / folder).is_dir() and self._has_no_manifest(folder)
        ]

    def _has_no_manifest(self, folder: str) -> bool:
        """Return whether nothing in ``folder``, not even a link, is its manifest."""
        return not os.path.lexists(self._root / folder / _MANIFEST_NAME)

    def manifest_stamps(self) -> dict[str, ManifestStamp | None]:
        """Return each folder under the root with its manifest's stamp.

        One directory listing and one ``stat`` per folder, no manifest read, so
        the catalog can ask on every query whether a sync renamed, added,
        removed or rewrote an album. A folder with no manifest has the stamp of
        the plain album last found there, or ``None``; when there is such a
        folder, a look for changes is started on another thread, and the query
        after it sees them. A missing root has no folders.

        Raises:
            OSError: If the root exists but cannot be listed.
        """
        if not PathStatus.of(self._root).is_directory:
            return {}
        stamps = {
            path.name: self._stamp(path / _MANIFEST_NAME)
            for path in self._root.iterdir()
            if path.is_dir()
        }
        bare = [folder for folder, stamp in stamps.items() if stamp is None]
        if any(not folder.startswith(".") for folder in bare):
            self.look_soon()
        plain = self._plain.albums
        return stamps | {f: plain[f].stamp for f in bare if f in plain}

    # None: no manifest to stat. A change, not a fault, is what this detects;
    # the scan that follows names any manifest it cannot read.
    @staticmethod
    def _stamp(manifest: Path) -> ManifestStamp | None:
        """Return the manifest's modification time, size and inode, if it has any."""
        try:
            status = manifest.stat()
        except OSError:
            return None
        return (status.st_mtime_ns, status.st_size, status.st_ino)

    def open(self, directory: str) -> PartStore:
        """Return the PartStore for a scan/create-validated directory, else raise.

        A plain album opens as the last look described it, less the files gone
        since: this lists the folder and reads no tags.

        Raises:
            AlbumNotFoundError: If the album's manifest is missing and the folder
                is not a plain album.
            OSError: If the manifest cannot be inspected or read safely.
        """
        path = self._contained_dir(directory)
        if directory in self._plain.albums and self._has_no_manifest(directory):
            return self._plain.open(directory)
        saved = AlbumManifestFile(path / _MANIFEST_NAME).read_saved()
        return FilesystemPartStore(path, AlbumManifest.from_json(saved))

    def create(self, draft: ManifestDraft) -> FilesystemPartStore:
        """Materialise ``draft`` into a fresh ``<slug>-<id>`` directory.

        The name is a single validated segment (``ProgramName``), so it cannot
        traverse; ``mkdir(exist_ok=False)`` is the second-line race guard behind
        ``AlbumId.mint``. The store owns the clock -- it stamps now.
        """
        segment = ProgramName(draft.locator)
        directory = self._contained_dir(segment.value)
        directory.mkdir(parents=True, exist_ok=False)
        store = FilesystemPartStore(directory, draft.stamped(datetime.now(UTC)))
        store.save_manifest()
        return store

    def delete(self, directory: str) -> None:
        """Remove a scan/create-validated album directory and every Part within it.

        ``directory`` is a locator produced by :meth:`scan`/:meth:`create`, so the
        single-segment + containment guard of :meth:`_contained_dir` reconfirms it
        cannot escape the root before the recursive unlink.

        Idempotent: an already-missing directory is "already deleted", not an
        error, so a caller can always forget its catalog entry without a stale dir
        leaving a ghost id. The containment guard still runs before any unlink.
        """
        path = self._contained_dir(directory)
        with contextlib.suppress(FileNotFoundError):
            shutil.rmtree(path)

    def _scan_one(self, manifest_path: Path) -> Album | None:
        """Return the Album for one manifest, or ``None`` to skip the directory.

        An escaping dir is an intentional debug-logged skip; a corrupt manifest
        is a real fault -- caught here and logged at ERROR with its directory
        rather than propagated out of ``scan`` to brick the whole daemon.
        """
        directory = manifest_path.parent
        if not self._is_contained(directory):
            logger.debug("skipping album dir outside root: %s", directory)
            return None
        try:
            obj = JsonObject.parse(
                AlbumManifestFile(manifest_path).read_text(), "manifest"
            )
            return Album(AlbumManifest.from_wire(obj), directory.name, self)
        except (ValueError, OSError) as exc:
            logger.error("skipping corrupt manifest in %s: %s", directory.name, exc)
            return None

    def _contained_dir(self, directory: str) -> Path:
        """Return ``root/directory`` for a single bare directory name, else raise.

        A locator is always one plain directory-name segment produced by ``scan``
        or ``create``, never a path. The shared :class:`ContainmentRoot` gate --
        the same :class:`~punt_vox.core.bare_name.BareName` structural check every
        store surface uses -- rejects anything that is not one filename segment:
        empty, ``.``, ``..``, ``a/b``, an absolute path, and separator-bearing
        spellings like ``./foo`` or ``foo/`` are all refused, so a locator can
        only ever name one album directory directly under the root.
        """
        return ContainmentRoot(self._root, _LOCATOR_LABEL).contained_child(directory)

    def _is_contained(self, directory: Path) -> bool:
        """Return whether ``directory`` resolves to a path under the root."""
        return directory.resolve().is_relative_to(self._root.resolve())
