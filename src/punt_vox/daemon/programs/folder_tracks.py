"""The MP3s in one folder as their tags describe them, and the index made of them."""

from __future__ import annotations

import os
import re
import time
from collections import Counter
from dataclasses import dataclass, replace
from itertools import count, filterfalse
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.audio_file import AUDIO_FAULTS, AudioLength, AudioTags
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

if TYPE_CHECKING:
    from collections.abc import Container, Iterable

    from punt_vox.daemon.programs.album_manifest import AlbumManifest

__all__ = [
    "REFRESH_SECONDS",
    "UNPROMPTED",
    "FolderTracks",
    "are_settled",
    "track_number",
    "tracks_in",
]

REFRESH_SECONDS: Final = 5.0
"""How often the folders are looked at, and how long a file must lie unchanged."""

UNPROMPTED: Final = PromptFingerprint.from_prompts("", ())
"""The fingerprint of an album no prompts made: its folder was copied in."""

# The name vox gives track N of an album it makes.
_MADE_TRACK: Final = re.compile(r"(?!000)(\d{3})\.mp3")


# None: vox did not name this file.
def track_number(name: str) -> int | None:
    """Return the number of the track vox gave this file name, if it did."""
    match = _MADE_TRACK.fullmatch(name)
    return int(match[1]) if match else None


def _is_settled(written: float) -> bool:
    """Return whether a file last written to at ``written`` is whole by now.

    One written to within the last ``REFRESH_SECONDS`` may still be being copied.
    """
    return not 0 <= time.time() - written < REFRESH_SECONDS


def are_settled(paths: Iterable[Path]) -> bool:
    """Return whether every one of these files is whole by now; this blocks.

    Raises:
        OSError: If a file cannot be inspected.
    """
    return all(_is_settled(path.stat().st_mtime) for path in paths)


def tracks_in(folder: Path, listed: Container[str]) -> list[Path]:
    """Return the MP3s in ``folder`` that count; this blocks.

    One that may still be being copied does not count yet, unless its name is in
    ``listed``: it is indexed.

    Raises:
        OSError: If the folder cannot be read.
    """
    with os.scandir(folder) as entries:
        return [
            Path(entry.path)
            for entry in entries
            if entry.name.lower().endswith(".mp3")
            and entry.is_file()
            and (entry.name in listed or _is_settled(entry.stat().st_mtime))
        ]


@final
@dataclass(frozen=True, slots=True)
class TaggedFile:
    """One MP3: its name, its tags and its length in milliseconds."""

    name: str
    tags: AudioTags
    duration_ms: int

    @property
    def position(self) -> tuple[int, bool, int, str]:
        """Return its place: by disc, track number, then name; unnumbered ones last."""
        track = self.tags.track
        return (self.tags.disc or 1, track == 0, track, self.name)


@final
@dataclass(frozen=True, slots=True)
class FolderTracks:
    """What one read of a folder found: its tracks in order, and what is no track."""

    folder: Path
    files: tuple[TaggedFile, ...]
    broken: dict[str, str]  # why each file is no MP3, by name
    unread: dict[str, str]  # why the host could not read a file this time, by name
    is_settled: bool  # False: a listed file may still be being copied, so is unread

    @classmethod
    def read(cls, folder: Path, paths: Iterable[Path]) -> Self:
        """Read the tags and length of each settled MP3 of ``folder``; this blocks."""
        files: list[TaggedFile] = []
        broken: dict[str, str] = {}
        unread: dict[str, str] = {}
        is_settled = True
        for path in paths:
            try:
                # Asked before the read: half an MP3 is a valid, shorter one.
                if not are_settled((path,)):
                    is_settled = False
                    continue
                length = AudioLength(path).read()
                files.append(TaggedFile(path.name, AudioTags.of(path), length))
            except AUDIO_FAULTS as exc:
                faults = unread if cls._is_of_host(exc) else broken
                faults[path.name] = str(exc)
        ordered = tuple(sorted(files, key=lambda file: file.position))
        return cls(folder, ordered, broken, unread, is_settled)

    @staticmethod
    def _is_of_host(fault: Exception) -> bool:
        """Return whether the system failed to read a file that may be sound.

        Mutagen wraps the system's error. It also raises a bare ``OSError`` of its
        own for some broken tags, which carries no error number.
        """
        return any(
            isinstance(error, OSError) and error.errno is not None
            for error in (fault, *fault.args)
        )

    def index(self, known: AlbumManifest, taken: Container[str]) -> AlbumManifest:
        """Return ``known`` brought in step with the folder.

        Its id, vibe, fingerprint, creation time, prompts and failed tracks stay.
        So do the name and style of an album made from prompts: ``music create``
        finds it by them, and pays for every track again when it does not.
        So does a track recorded while the folder was being read, and one whose file
        is away. ``taken`` are the names of the other albums.
        """
        is_made = known.prompt_fingerprint != UNPROMPTED
        tags = known.tags if is_made else self._tags(known.tags).made_unique(taken)
        return known.reindexed(tags, self._entries(known), len(self.broken))

    def _tags(self, known: AlbumTags) -> AlbumTags:
        """Return the style and name most files give; ``known`` fills the gaps."""
        return AlbumTags(
            style=self._commonest(f.tags.genre for f in self.files) or known.style,
            vibe=known.vibe,
            name=self._commonest(f.tags.album for f in self.files) or known.name,
        )

    def _entries(self, known: AlbumManifest) -> tuple[PartEntry, ...]:
        """Return an entry per track, with its prompt, and the kept entries."""
        kept = self._kept(known)
        indices = self._indices(known, kept)
        prompts = {entry.file: entry.prompt for entry in known.parts}
        found = (
            PartEntry(
                indices[file.name],
                file.name,
                PartStatus.READY,
                file.duration_ms,
                prompt=prompts.get(file.name),
            )
            for file in self.files
        )
        return (*kept, *found)

    def _kept(self, known: AlbumManifest) -> tuple[PartEntry, ...]:
        """Return the entries of ``known`` whose files gave no track.

        A failed track stays as it is, and so does one that is there but was not
        read. One whose file is away or broken stays, unplayable, until the file is
        whole: a sync may still be bringing it.
        """
        read = {file.name for file in self.files}
        rest = (entry for entry in known.parts if entry.file not in read)
        return tuple(map(self._as_found, rest))

    def _as_found(self, entry: PartEntry) -> PartEntry:
        """Return the entry, marked pending if its finished track has no whole file."""
        is_there = (self.folder / entry.file).exists() and entry.file not in self.broken
        if is_there or not entry.is_ready:
            return entry
        return replace(entry, status=PartStatus.PENDING, duration_ms=None)

    def _indices(
        self, known: AlbumManifest, kept: tuple[PartEntry, ...]
    ) -> dict[str, int]:
        """Return the number of each track, by file name.

        A track vox made keeps the number in its file name, which a creation goes
        by. Any other takes the next number that is free, in order, after those of
        the tracks vox makes if it did make this album.
        """
        is_made = known.prompt_fingerprint != UNPROMPTED
        made = self._made() if is_made else {}
        floor = known.format.pool_size if is_made else 0
        used = {*made.values(), *(entry.index for entry in kept)}
        free = filterfalse(used.__contains__, count(floor + 1))
        others = (file.name for file in self.files if file.name not in made)
        return made | dict(zip(others, free, strict=False))

    def _made(self) -> dict[str, int]:
        """Return the number in the name of each file named as vox names a track."""
        numbers = {file.name: track_number(file.name) for file in self.files}
        return {name: number for name, number in numbers.items() if number}

    @staticmethod
    def _commonest(values: Iterable[str]) -> str:
        """Return the most common value; empty when every file lacks it."""
        ranked = Counter(filter(None, values)).most_common(1)
        return ranked[0][0] if ranked else ""
