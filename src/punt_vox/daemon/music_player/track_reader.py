"""Read what the player shows of an album's tracks out of their audio files."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.programs.album_details import AlbumDetails
from punt_vox.daemon.programs.audio_file import AUDIO_FAULTS, AudioLength, AudioTags
from punt_vox.daemon.programs.part_location import PartLocation
from punt_vox.daemon.programs.track_details import TrackDetails

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.daemon.music_player.album_cover import CoverShelf
    from punt_vox.daemon.programs.part_entry import PartEntry

__all__ = ["TrackReader"]

logger = logging.getLogger(__name__)

type _Stamp = tuple[int, int, int]  # modification time, size and inode


@final
@dataclass(frozen=True, slots=True)
class _Reading:
    """What one file gave, and the file's stamp when it gave it.

    ``stamp`` is ``None`` when something could not be read, so it is tried again.
    """

    details: TrackDetails
    cover: Path | None = None
    stamp: _Stamp | None = None

    def holds_for(self, stamp: _Stamp | None) -> bool:
        """Return whether the file is unchanged and its cover is still on the shelf."""
        if self.stamp is None or self.stamp != stamp:
            return False
        return self.cover is None or self.cover.is_file()


@final
@dataclass(frozen=True, slots=True)
class _Faults:
    """What went wrong while one file was read; each step goes on without the last."""

    seen: list[str] = field(default_factory=list[str])

    def attempt[T](self, step: Callable[[], T], otherwise: T) -> T:
        """Return what ``step`` reads, or ``otherwise`` when the file is at fault."""
        try:
            return step()
        except AUDIO_FAULTS as exc:
            self.seen.append(f"{type(exc).__name__}: {exc}")
            return otherwise


@final
class TrackReader:
    """Read the details and covers of an album's finished tracks, blocking.

    A file that has not changed since the last read of the album is not read again.
    A track whose file says nothing, or cannot be read, is called "Track 2" by its
    number. The reason is logged once, until the file reads well or fails otherwise.
    """

    __slots__ = ("_known", "_reported", "_shelf")
    _shelf: CoverShelf
    _known: dict[tuple[Path, PartEntry], _Reading]  # of the album last read
    _reported: dict[Path, str]  # file -> the faults already logged for it

    def __new__(cls, shelf: CoverShelf) -> Self:
        """Create a reader that has read nothing and puts covers on ``shelf``."""
        self = super().__new__(cls)
        self._shelf = shelf
        self._known = {}
        self._reported = {}
        return self

    def read(self, directory: Path, parts: tuple[PartEntry, ...]) -> AlbumDetails:
        """Return the details of ``parts``, in order, from their files."""
        self._known = {
            (directory, part): self._reading(directory, part) for part in parts
        }
        readings = tuple(self._known.values())
        covers = tuple(reading.cover for reading in readings)
        self._shelf.keep_only_recent({cover for cover in covers if cover is not None})
        return AlbumDetails(tuple(reading.details for reading in readings), covers)

    def _reading(self, directory: Path, part: PartEntry) -> _Reading:
        """Return what the part's file gives, reading it only if it has changed."""
        faults = _Faults()
        location = PartLocation(directory, part.file)
        path = faults.attempt(partial(ContainmentRoot.part_file, location), None)
        if path is None:
            reading = _Reading(self._details(AudioTags(), part, part.duration_ms))
        else:
            stamp = faults.attempt(partial(self._stamp, path), None)
            known = self._known.get((directory, part))
            if known is not None and known.holds_for(stamp):
                return known
            reading = self._read_file(path, part, faults, stamp)
        self._report(directory / part.file, "; ".join(faults.seen))
        return reading

    def _read_file(
        self, path: Path, part: PartEntry, faults: _Faults, stamp: _Stamp | None
    ) -> _Reading:
        """Read the file's tags and cover, and the length if the manifest has none."""
        tags = faults.attempt(partial(AudioTags.of, path), AudioTags())
        cover = faults.attempt(partial(self._shelf.put, tags.pictures), None)
        length = part.duration_ms
        if length is None:
            length = faults.attempt(AudioLength(path).read, None)
        details = self._details(tags, part, length)
        return _Reading(details, cover, None if faults.seen else stamp)

    @staticmethod
    def _stamp(path: Path) -> _Stamp:
        """Return what changes when the file is written again or replaced."""
        status = path.lstat()
        return (status.st_mtime_ns, status.st_size, status.st_ino)

    @staticmethod
    def _details(tags: AudioTags, part: PartEntry, length: int | None) -> TrackDetails:
        """Return the track as shown; a title that is the file's name is no name."""
        nameless = tags.title in {"", part.file, part.file.partition(".")[0]}
        title = f"Track {part.index}" if nameless else tags.title
        return TrackDetails(title, tags.tempo_and_key, length)

    def _report(self, path: Path, faults: str) -> None:
        """Log ``faults`` unless they are the ones last logged for this file."""
        if self._reported.pop(path, "") != faults and faults:
            logger.warning("music: could not read all of %s: %s", path, faults)
        if faults:
            self._reported[path] = faults
