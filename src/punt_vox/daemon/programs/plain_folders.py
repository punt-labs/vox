"""Find the folders of MP3s under the music root that have no manifest.

Reading tags is slow, so it never happens where the catalog asks its questions.
A *look* walks the folders, reads the tags of new and changed files only, and
publishes the albums it found; the catalog's queries read what was last published.
"""

from __future__ import annotations

import logging
import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Thread
from typing import TYPE_CHECKING, Final, Self, final

from mutagen.mp3 import MP3

from punt_vox.core.bare_name import BareName
from punt_vox.daemon.programs.audio_file import AUDIO_FAULTS
from punt_vox.daemon.programs.plain_album import PlainAlbum, PlainPartStore, PlainTrack
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.plain_album import FileStamp

__all__ = ["PlainFolders"]

logger = logging.getLogger(__name__)

# A manifest, or one a sync or an atomic write has not finished:
# ``.syncthing.manifest.json.tmp``, ``.manifest.json.x1y2.tmp``.
_MANIFEST: Final = "manifest.json"

# How vox names an album's folder and its tracks. Together, and with no manifest,
# they are an album whose manifest a sync has not delivered yet.
_VOX_FOLDER: Final = re.compile(r"-[0-9a-f]{6}$")
_VOX_TRACK: Final = re.compile(r"\d{3}\.mp3$")

# A folder is read once nothing in it has changed for this long, so one that is
# still being copied is not listed half full.
_QUIET_SECONDS: Final = 2.0

# How often the catalog's queries may start a look.
_LOOK_SECONDS: Final = 2.0


@final
@dataclass(frozen=True, slots=True)
class FolderFiles:
    """The regular files directly in one folder; a link or a folder is not one."""

    folder: str
    changed: float  # when the folder or a file in it last changed
    statuses: dict[str, os.stat_result]  # by file name

    @classmethod
    def of(cls, path: Path) -> Self:
        """List the folder at ``path``.

        Raises:
            OSError: If the folder or a file in it cannot be inspected.
        """
        with os.scandir(path) as entries:
            found = {e.name: e.stat(follow_symlinks=False) for e in entries}
        changed = max(s.st_ctime for s in (path.stat(), *found.values()))
        regular = {n: s for n, s in found.items() if stat.S_ISREG(s.st_mode)}
        return cls(path.name, changed, regular)

    @property
    def await_a_manifest(self) -> bool:
        """Return whether they are a vox album whose manifest is not here yet."""
        if any(_MANIFEST in name for name in self.statuses):
            return True
        is_named_by_vox = _VOX_FOLDER.search(self.folder) is not None
        return is_named_by_vox and any(map(_VOX_TRACK.match, self.statuses))

    @property
    def audio(self) -> dict[str, FileStamp]:
        """Return the files named like MP3s, each with what tells it has changed."""
        return {
            name: (s.st_mtime_ns, s.st_ctime_ns, s.st_size, s.st_ino)
            for name, s in self.statuses.items()
            if name.lower().endswith(".mp3") and not name.startswith(".")
        }


@final
class PlainFolders:
    """The plain albums under one root, as the last look found them."""

    __slots__ = (
        "_albums",
        "_clock",
        "_looked",
        "_looking",
        "_noted",
        "_root",
        "_tracks",
    )
    _root: Path
    _clock: Callable[[], float]
    _looking: Lock  # held by the one look that runs
    _looked: float | None  # monotonic time of the last look; None before the first
    _albums: dict[str, PlainAlbum]  # by folder; replaced whole, never changed
    _tracks: dict[str, dict[str, PlainTrack]]  # by folder and file; the look's own
    _noted: set[tuple[str, str]]  # the faults already logged, by folder

    def __new__(cls, root: Path, clock: Callable[[], float] = time.time) -> Self:
        """Watch ``root``; ``clock`` tells the time file changes are stamped with."""
        self = super().__new__(cls)
        self._root = root
        self._clock = clock
        self._looking = Lock()
        self._looked = None
        self._albums = {}
        self._tracks = {}
        self._noted = set()
        return self

    @property
    def albums(self) -> dict[str, PlainAlbum]:
        """Return the albums the last look found, by folder."""
        return self._albums

    @property
    def is_unseen(self) -> bool:
        """Return whether no look has finished yet."""
        return self._looked is None

    def open(self, folder: str) -> PlainPartStore:
        """Open a plain album as last described, less the files gone since.

        Raises:
            AlbumNotFoundError: If ``folder`` is no plain album, or has no track left.
            OSError: If the folder cannot be listed.
        """
        album = self._albums.get(folder)
        try:
            if album is not None:
                return PlainPartStore(
                    album, FolderFiles.of(self._root / folder).statuses
                )
        except FileNotFoundError:
            logger.debug("music folder %r has gone", folder)
        raise AlbumNotFoundError(f"no saved album at directory {folder!r}")

    def look(self) -> None:
        """Bring the albums in step with the folders, reading new and changed files.

        It blocks on the disk, and waits for a look that is already running, so
        it is never called on the event loop.
        """
        with self._looking:
            try:
                folders = self._folders()
            except OSError as exc:
                self._note("", f"cannot look for folders of MP3s: {exc.strerror}")
                return
            tracks = {folder.name: self._tracks_in(folder) for folder in folders}
            self._albums = {
                name: album
                for name, found in tracks.items()
                if (album := self._described(name, found)) is not None
            }
            self._tracks = tracks
            self._looked = time.monotonic()

    def look_soon(self) -> None:
        """Start a look on its own thread, unless one runs or ran just now."""
        if self._looking.locked():
            return
        if self._looked is None or time.monotonic() - self._looked >= _LOOK_SECONDS:
            Thread(target=self.look, name="plain-mp3-look", daemon=True).start()

    def _folders(self) -> list[Path]:
        """Return the folders directly under the root, hidden ones and links left out.

        Raises:
            OSError: If the root exists but cannot be listed.
        """
        try:
            with os.scandir(self._root) as entries:
                return [
                    Path(entry.path)
                    for entry in entries
                    if entry.is_dir(follow_symlinks=False)
                    and not entry.name.startswith(".")
                ]
        except FileNotFoundError:
            return []

    def _tracks_in(self, folder: Path) -> dict[str, PlainTrack]:
        """Return the MP3s of ``folder`` by file name; none unless it is plain.

        What the last look found stands while the folder is still changing or
        cannot be read.
        """
        known = self._tracks.get(folder.name, {})
        try:
            if os.path.lexists(folder / _MANIFEST):
                return {}
            files = FolderFiles.of(folder)
        except FileNotFoundError:
            return known
        except OSError as exc:
            self._note(folder.name, f"cannot read the folder: {exc.strerror}")
            return known
        if files.await_a_manifest:
            self._note(folder.name, "a vox album without its manifest; not listed")
            return {}
        audio = files.audio
        is_quiet = abs(self._clock() - files.changed) >= _QUIET_SECONDS
        if not is_quiet or audio == {n: track.stamp for n, track in known.items()}:
            return known
        return self._read(folder, audio, known)

    def _read(
        self, folder: Path, audio: dict[str, FileStamp], known: dict[str, PlainTrack]
    ) -> dict[str, PlainTrack]:
        """Return a track for each file of ``audio``, reusing the unchanged ones.

        A file that is no MP3 is kept as unreadable, so it is read once. One the
        disk would not give up is left out, so the next look tries it again.
        """
        tracks: dict[str, PlainTrack] = {}
        for name, stamp in sorted(audio.items()):
            if (track := known.get(name)) is not None and track.stamp == stamp:
                tracks[name] = track
                continue
            try:
                tracks[name] = self._track(folder / name, stamp)
            except AUDIO_FAULTS as exc:
                self._note(folder.name, f"skipping {name!r}: {self._cause(exc)}")
                if not isinstance(exc, OSError):
                    tracks[name] = PlainTrack(name, stamp, is_readable=False)
        return tracks

    @staticmethod
    def _track(path: Path, stamp: FileStamp) -> PlainTrack:
        """Read the tags and the length of the MP3 at ``path``.

        Raises:
            MutagenError: If the file holds no MP3 audio, or its tags are damaged.
            ValueError: If the file's name could not be asked for by a client.
            OSError: If the file cannot be read.
        """
        BareName(path.name, "file name")
        with path.open("rb") as handle:
            return PlainTrack.of(path.name, stamp, MP3(handle))

    # None: no file in the folder is a readable MP3, so it is no album.
    def _described(
        self, folder: str, tracks: dict[str, PlainTrack]
    ) -> PlainAlbum | None:
        """Return the album ``tracks`` make, the one already made if none changed."""
        if tracks is self._tracks.get(folder):
            return self._albums.get(folder)
        readable = [track for track in tracks.values() if track.is_readable]
        if not readable:
            return None
        try:
            BareName(folder, "folder name")
        except ValueError as exc:
            self._note(folder, f"not listed: {exc}")
            return None
        return PlainAlbum.of(folder, readable)

    @staticmethod
    def _cause(exc: Exception) -> str:
        """Return why a file was skipped, without the path an ``OSError`` carries."""
        return str(exc.strerror if isinstance(exc, OSError) else exc)

    def _note(self, folder: str, fault: str) -> None:
        """Log ``fault`` of ``folder`` the first time a look meets it."""
        if (folder, fault) not in self._noted:
            self._noted.add((folder, fault))
            logger.warning("music folder %r: %s", folder, fault)
