"""Filesystem implementations of the album persistence protocols.

These are the *only* modules that touch the disk for album data: all ``pathlib``
access, directory globbing, and atomic manifest writes live here. Each album is a
``<slug>-<id>`` directory under a shared root, holding a ``manifest.json`` (UTF-8)
and its ``NNN.mp3`` Part files. Manifest writes are atomic and fsynced (temp file
+ ``os.replace``) so a crash mid-write never leaves a torn manifest. This is the
seam that dereferences an opaque locator to a ``Path``.
"""

from __future__ import annotations

import contextlib
import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.atomic_file import AtomicFile
from punt_vox.types_programs.identifiers import ProgramName
from punt_vox.types_programs.wire import JsonObject
from punt_vox.voxd.containment import ContainmentRoot
from punt_vox.voxd.path_status import PathStatus
from punt_vox.voxd.programs.album_manifest import AlbumManifest, ManifestDraft
from punt_vox.voxd.programs.album_manifest_file import AlbumManifestFile
from punt_vox.voxd.programs.catalog import Album
from punt_vox.voxd.programs.part_entry import PartEntry

if TYPE_CHECKING:
    from punt_vox.voxd.programs.part import Part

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
class FilesystemProgramStore:
    """The set of albums under one root directory (``~/Music/vox``)."""

    __slots__ = ("_root",)
    _root: Path

    def __new__(cls, root: Path) -> Self:
        """Create a filesystem program store."""
        self = super().__new__(cls)
        self._root = root
        return self

    @property
    def root(self) -> Path:
        """Return the programs root directory."""
        return self._root

    def scan(self) -> tuple[Album, ...]:
        """Return every saved album, in per-album isolation.

        The one startup disk walk. Each ``*/manifest.json`` is scanned alone, so a
        single escaping, idless-legacy, or corrupt directory is skipped without
        aborting the walk -- one torn file can never brick the catalog or daemon.
        A missing root is an empty catalog; a root that exists but cannot be read
        raises, so an access fault surfaces at startup rather than masquerading as
        an empty music library.

        Raises:
            OSError: If the store exists but cannot be enumerated.
        """
        if not PathStatus.of(self._root).is_directory:
            return ()
        albums = [
            album
            for path in sorted(self._root.glob(f"*/{_MANIFEST_NAME}"))
            if (album := self._scan_one(path)) is not None
        ]
        return tuple(albums)

    def folder_names(self) -> frozenset[str]:
        """Return the name of every folder under the root; none when it is absent.

        One directory listing and no manifest reads, so the catalog can ask on
        every query whether a sync renamed, added or removed an album folder.

        Raises:
            OSError: If the root exists but cannot be listed.
        """
        if not PathStatus.of(self._root).is_directory:
            return frozenset()
        return frozenset(path.name for path in self._root.iterdir() if path.is_dir())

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

        Three skips, two log levels: an escaping dir and an idless legacy
        record are intentional debug-logged skips; a corrupt id-bearing manifest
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
            if obj.opt_str("id") is None:
                logger.debug("skipping idless legacy album dir: %s", directory)
                return None
            return Album(AlbumManifest.from_wire(obj), directory.name, self)
        except (ValueError, OSError) as exc:
            logger.error("skipping corrupt manifest in %s: %s", directory.name, exc)
            return None

    def _contained_dir(self, directory: str) -> Path:
        """Return ``root/directory`` for a single bare directory name, else raise.

        A locator is always one plain directory-name segment produced by ``scan``
        or ``create``, never a path. The shared :class:`ContainmentRoot` gate --
        the same :class:`~punt_vox.bare_name.BareName` structural check every
        store surface uses -- rejects anything that is not one filename segment:
        empty, ``.``, ``..``, ``a/b``, an absolute path, and separator-bearing
        spellings like ``./foo`` or ``foo/`` are all refused, so a locator can
        only ever name one album directory directly under the root.
        """
        return ContainmentRoot(self._root, _LOCATOR_LABEL).contained_child(directory)

    def _is_contained(self, directory: Path) -> bool:
        """Return whether ``directory`` resolves to a path under the root."""
        return directory.resolve().is_relative_to(self._root.resolve())
