"""Filesystem implementations of the album persistence protocols.

These are the *only* modules that touch the disk for album data: all ``pathlib``
access, directory globbing, and atomic manifest writes live here. Each album is a
``<slug>-<id>`` directory under a shared root, holding a ``manifest.json`` (UTF-8)
and its ``NNN.mp3`` Part files. Manifest writes are atomic and fsynced (temp file
+ ``os.replace``) so a crash mid-write never leaves a torn manifest.
``FilesystemProgramStore`` turns an album's opaque locator into a ``Path``.
"""

from __future__ import annotations

import contextlib
import logging
import shutil
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.path_status import PathStatus
from punt_vox.daemon.programs.album_manifest import AlbumManifest, ManifestDraft
from punt_vox.daemon.programs.album_manifest_file import AlbumManifestFile
from punt_vox.daemon.programs.catalog import Album
from punt_vox.daemon.programs.catalog_rescan import AlbumHome
from punt_vox.daemon.programs.mp3_file import readable_tags, recorded_length
from punt_vox.daemon.programs.part_entry import PartEntry

if TYPE_CHECKING:
    from collections.abc import Iterable

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.audio_tags import AudioTags
    from punt_vox.daemon.programs.catalog_rescan import ManifestStamp
    from punt_vox.daemon.programs.part import Part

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

    @staticmethod
    def tags_of(audio: Path) -> AudioTags:
        """Return the ID3 tags of ``audio``, or none, with the reason logged."""
        return readable_tags(audio)

    @staticmethod
    # None: the audio could not be measured, which stops nothing.
    def length_of(audio: Path) -> int | None:
        """Return the milliseconds ``audio`` plays; a fault is logged."""
        return recorded_length(audio)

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
        file = AlbumManifestFile(self._directory / _MANIFEST_NAME)
        updated = AlbumManifest.from_json(file.read_saved()).with_part(entry)
        file.write(updated)
        self._manifest = updated

    def save_manifest(self) -> None:
        """Write the current manifest atomically."""
        self.prepare()
        AlbumManifestFile(self._directory / _MANIFEST_NAME).write(self._manifest)


@final
class AlbumCopies:
    """Choose one folder per album id when a sync leaves a conflict copy.

    The folder the last scan chose wins, so a copy never takes the place of the
    album already listed. After a start none is chosen yet: the folder vox named
    wins, then the one that has the album's name, then the first named for the id
    -- the choice :class:`AlbumHome` makes when it follows a renamed album -- then
    the first. Each conflict is logged once, though every scan finds it again.
    """

    __slots__ = ("_chosen", "_logged")
    _chosen: dict[AlbumId, str]  # the folder the last scan gave each album
    _logged: set[frozenset[str]]  # the sets of folders the last scan reported

    def __new__(cls) -> Self:
        """Create a chooser that has reported no conflict."""
        self = super().__new__(cls)
        self._chosen = {}
        self._logged = set()
        return self

    def distinct(self, albums: Iterable[Album]) -> tuple[Album, ...]:
        """Return one copy of each album, in the order the albums came.

        Each set of folders holding one album is logged the first time a scan finds
        it. Copying a folder is no fault: the copy is made an album of its own.
        """
        groups = self._grouped(albums)
        chosen = tuple(map(self._preferred, groups))
        shared = {
            folders: album.locator
            for folders, album in zip(map(self._folders, groups), chosen, strict=True)
            if len(folders) > 1
        }
        for folders in shared.keys() - self._logged:
            logger.info(
                "one album is in more than one folder (%s); listing %r",
                ", ".join(sorted(folders)),
                shared[folders],
            )
        self._logged = set(shared)
        self._chosen = {album.id: album.locator for album in chosen}
        return chosen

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

    def _preferred(self, copies: list[Album]) -> Album:
        """Return the copy most likely to be the original, as the class says."""
        return max(sorted(copies, key=lambda copy: copy.locator), key=self._claim)

    def _claim(self, copy: Album) -> tuple[bool, bool, bool, bool]:
        """Return how good ``copy``'s claim to be the original is; higher is better."""
        folder = copy.locator
        return (
            folder == self._chosen.get(copy.id),
            copy.manifest.is_made_in(folder),
            folder == copy.manifest.tags.name,
            bool(AlbumHome.named_for((folder,), copy.id)),
        )


@final
class FilesystemProgramStore:
    """The set of albums under one root directory (``~/Music/vox``)."""

    __slots__ = ("_copies", "_root")
    _root: Path
    _copies: AlbumCopies

    def __new__(cls, root: Path) -> Self:
        """Create a filesystem program store."""
        self = super().__new__(cls)
        self._root = root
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

        Raises:
            OSError: If the store exists but cannot be enumerated.
        """
        if not PathStatus.of(self._root).is_directory:
            return ()
        scanned = map(self._scan_one, sorted(self._root.glob(f"*/{_MANIFEST_NAME}")))
        return self._copies.distinct(album for album in scanned if album is not None)

    def manifest_stamps(self) -> dict[str, ManifestStamp | None]:
        """Return each folder under the root with its manifest's stamp.

        One directory listing and one ``stat`` per folder, no manifest read, so
        the catalog can ask on every query whether a sync renamed, added,
        removed or rewrote an album. ``None`` marks a folder with no manifest
        to stat; a missing root has no folders.

        Raises:
            OSError: If the root exists but cannot be listed.
        """
        if not PathStatus.of(self._root).is_directory:
            return {}
        return {
            path.name: self._stamp(path / _MANIFEST_NAME)
            for path in self._root.iterdir()
            if path.is_dir()
        }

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

    def open(self, directory: str) -> FilesystemPartStore:
        """Return the PartStore for a scan/create-validated directory, else raise.

        Raises:
            AlbumNotFoundError: If the album's manifest is missing.
            OSError: If the manifest cannot be inspected or read safely.
        """
        path = self._contained_dir(directory)
        manifest = AlbumManifest.from_json(
            AlbumManifestFile(path / _MANIFEST_NAME).read_saved()
        )
        return FilesystemPartStore(path, manifest)

    def create(self, draft: ManifestDraft) -> FilesystemPartStore:
        """Materialise ``draft`` into a fresh ``<slug>-<id>`` directory.

        The name is a single validated segment (``ProgramName``), so it cannot
        traverse; ``mkdir(exist_ok=False)`` is the second-line race guard behind
        ``AlbumId.mint``. The store owns the clock -- it stamps now. A folder
        whose manifest cannot be written is removed: no scan would ever list it.

        Raises:
            OSError: If the directory or its manifest cannot be written.
        """
        segment = ProgramName(draft.locator)
        directory = self._contained_dir(segment.value)
        directory.mkdir(parents=True, exist_ok=False)
        store = FilesystemPartStore(directory, draft.stamped(datetime.now(UTC)))
        try:
            store.save_manifest()
        except OSError:
            # What the caller must hear is the failed write, not a failed cleanup.
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return store

    def save(self, directory: str, manifest: AlbumManifest) -> None:
        """Write ``manifest`` into an album folder that is there.

        Raises:
            OSError: If the folder has gone or cannot be written.
        """
        path = self._contained_dir(directory)
        AlbumManifestFile(path / _MANIFEST_NAME).write(manifest)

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
            text = AlbumManifestFile(manifest_path).read_text()
            return Album(AlbumManifest.from_json(text), directory.name, self)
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
