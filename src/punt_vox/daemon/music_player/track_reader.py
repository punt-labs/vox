"""Read what the player shows of an album's tracks out of their audio files."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.album_details import AlbumDetails
from punt_vox.daemon.programs.audio_file import (
    AUDIO_FAULTS,
    AudioLength,
    AudioTags,
    Picture,
)
from punt_vox.daemon.programs.short_title import ShortTitle
from punt_vox.daemon.programs.track_details import TrackDetails
from punt_vox.daemon.programs.track_naming import TrackPrompt

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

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
    cover: Path | None
    stamp: _Stamp | None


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

    What is shown is what the file's ID3 tags say, and the length of its audio. A
    file that has not changed since the last read of the album is not read again.
    A track whose file says nothing, or cannot be read, is called "Track 2" by its
    number. The reason is logged once, until the file reads well or fails otherwise.
    """

    __slots__ = ("_covers", "_known", "_reported")
    _covers: Path
    _known: dict[tuple[Path, PartEntry], _Reading]  # of the album last read
    _reported: dict[Path, str]  # file -> the faults already logged for it

    def __new__(cls, covers: Path) -> Self:
        """Create a reader that has read nothing and writes covers into ``covers``."""
        self = super().__new__(cls)
        self._covers = covers
        self._known = {}
        self._reported = {}
        return self

    def read(self, directory: Path, parts: tuple[PartEntry, ...]) -> AlbumDetails:
        """Return the details of ``parts``, in order, from their files."""
        self._known = {
            (directory, part): self._reading(directory, part) for part in parts
        }
        readings = tuple(self._known.values())
        return AlbumDetails(
            tuple(reading.details for reading in readings),
            tuple(reading.cover for reading in readings),
        )

    def _reading(self, directory: Path, part: PartEntry) -> _Reading:
        """Return what the part's file gives, reading it only if it has changed."""
        path = directory / part.file
        faults = _Faults()
        stamp = faults.attempt(partial(self._stamp, path), None)
        known = self._known.get((directory, part))
        if known is not None and stamp is not None and known.stamp == stamp:
            return known
        reading = self._read_file(path, part, faults, stamp)
        self._report(path, "; ".join(faults.seen))
        return reading

    def _read_file(
        self, path: Path, part: PartEntry, faults: _Faults, stamp: _Stamp | None
    ) -> _Reading:
        """Read the file's tags, cover and length.

        The manifest's length stands in only for audio that cannot be measured.
        """
        if stamp is None:
            return _Reading(
                self._details(AudioTags(), part, part.duration_ms), None, None
            )
        tags = faults.attempt(partial(AudioTags.of, path), AudioTags())
        length = faults.attempt(AudioLength(path).read, part.duration_ms)
        cover = None
        if tags.cover is not None:
            cover = faults.attempt(partial(self._cover_file, tags.cover), None)
        details = self._details(tags, part, length)
        return _Reading(details, cover, None if faults.seen else stamp)

    @staticmethod
    def _stamp(path: Path) -> _Stamp:
        """Return what changes when the file is written again or replaced."""
        status = path.stat()
        return (status.st_mtime_ns, status.st_size, status.st_ino)

    def _cover_file(self, picture: Picture) -> Path:
        """Return the file holding ``picture``, which tracks with the same one share."""
        name = hashlib.md5(picture.data, usedforsecurity=False).hexdigest()
        path = self._covers / f"{name}.{picture.mime.rpartition('/')[2]}"
        # A file cut short by a full disk is the wrong size, and is written again.
        if not path.is_file() or path.stat().st_size != len(picture.data):
            self._covers.mkdir(parents=True, exist_ok=True)
            path.write_bytes(picture.data)
        return path

    @classmethod
    def _details(
        cls, tags: AudioTags, part: PartEntry, length: int | None
    ) -> TrackDetails:
        """Return the track as shown; a title that is the file's name is no name."""
        title, tempo, key = tags.title, tags.tempo, tags.key
        if cls._is_prompt(tags, part):
            prompt = TrackPrompt(title)
            title = prompt.name
            tempo = tempo or ("" if prompt.bpm is None else f"{prompt.bpm} BPM")
            key = key or ("" if prompt.key is None else prompt.key.words)
        if title in {"", part.file, part.file.partition(".")[0]}:
            title = f"Track {part.index}"
        return TrackDetails(title, ", ".join(filter(None, (tempo, key))), length)

    @staticmethod
    def _is_prompt(tags: AudioTags, part: PartEntry) -> bool:
        """Return whether the title is the prompt the track was made from.

        The names vox gives are short and never state a tempo. Of the other titles,
        a prompt is one the manifest records, or, where it records none, one on a
        file by vox itself.
        """
        if (
            len(tags.title) <= ShortTitle.MAX_CHARS
            and TrackPrompt(tags.title).bpm is None
        ):
            return False
        if part.prompt is not None:
            return tags.title in part.prompt
        return tags.artist == "vox"

    def _report(self, path: Path, faults: str) -> None:
        """Log ``faults`` unless they are the ones last logged for this file."""
        if self._reported.pop(path, "") != faults and faults:
            logger.warning("music: could not read all of %s: %s", path, faults)
        if faults:
            self._reported[path] = faults
