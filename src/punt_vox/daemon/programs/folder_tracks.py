"""The MP3s in one folder as their tags describe them, and the index made of them."""

from __future__ import annotations

import os
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.audio_file import AUDIO_FAULTS, AudioLength, AudioTags
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

if TYPE_CHECKING:
    from collections.abc import Container, Iterable

    from punt_vox.daemon.programs.album_manifest import AlbumManifest

__all__ = ["REFRESH_SECONDS", "UNPROMPTED", "FolderTracks", "tracks_in"]

REFRESH_SECONDS: Final = 5.0
"""How often the folders are looked at, and how long a file must lie unchanged."""

UNPROMPTED: Final = PromptFingerprint.from_prompts("", ())
"""The fingerprint of an album no prompts made: its folder was copied in."""

# The name vox gives track N of an album it makes.
_MADE_TRACK: Final = re.compile(r"(\d{3})\.mp3")


def tracks_in(folder: Path, listed: Container[str]) -> list[Path]:
    """Return the MP3s in ``folder`` that count; this blocks.

    One written to within the last ``REFRESH_SECONDS`` may still be being copied,
    so it does not count yet, unless its name is in ``listed``: it is indexed.

    Raises:
        OSError: If the folder cannot be read.
    """
    now = time.time()
    with os.scandir(folder) as entries:
        return [
            Path(entry.path)
            for entry in entries
            if entry.name.lower().endswith(".mp3")
            and entry.is_file()
            and (
                entry.name in listed
                or not 0 <= now - entry.stat().st_mtime < REFRESH_SECONDS
            )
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
    """What one read of a folder found: its tracks in order, and the broken files."""

    folder: Path
    files: tuple[TaggedFile, ...]
    skipped: dict[str, str]  # why each broken file could not be read, by name

    @classmethod
    def read(cls, folder: Path, paths: Iterable[Path]) -> Self:
        """Read the tags and length of each MP3 of ``folder``; this blocks."""
        files: list[TaggedFile] = []
        skipped: dict[str, str] = {}
        for path in paths:
            try:
                length = AudioLength(path).read()
                files.append(TaggedFile(path.name, AudioTags.of(path), length))
            except AUDIO_FAULTS as exc:
                skipped[path.name] = str(exc)
        ordered = tuple(sorted(files, key=lambda file: file.position))
        return cls(folder, ordered, skipped)

    def index(self, known: AlbumManifest, taken: Container[str]) -> AlbumManifest:
        """Return ``known`` brought in step with the folder.

        Its id, vibe, fingerprint, creation time, prompts and failed tracks stay.
        So does a track recorded while the folder was being read. ``taken`` are
        the names of the other albums.
        """
        tags = AlbumTags(
            style=self._commonest(f.tags.genre for f in self.files) or known.tags.style,
            vibe=known.tags.vibe,
            name=self._commonest(f.tags.album for f in self.files) or known.tags.name,
        )
        parts = self._entries(known)
        return known.reindexed(tags.made_unique(taken), parts, len(self.skipped))

    def _entries(self, known: AlbumManifest) -> tuple[PartEntry, ...]:
        """Return an entry per track, with its prompt, and the kept entries."""
        read = {file.name for file in self.files}
        kept = [e for e in known.parts if e.file not in read and self._still_holds(e)]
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

    def _still_holds(self, entry: PartEntry) -> bool:
        """Return whether an entry whose file was not read stays in the index."""
        if not entry.is_ready:
            return True
        return entry.file not in self.skipped and (self.folder / entry.file).exists()

    def _indices(self, known: AlbumManifest, kept: list[PartEntry]) -> dict[str, int]:
        """Return the number of each track, by file name.

        A track vox made keeps the number in its file name, which a creation goes
        by. Any other is numbered in order, after the tracks vox makes if it did
        make this album.
        """
        is_made = known.prompt_fingerprint != UNPROMPTED
        made = self._made() if is_made else {}
        floor = known.format.pool_size if is_made else 0
        last = max((floor, *made.values(), *(entry.index for entry in kept)))
        others = (file.name for file in self.files if file.name not in made)
        return made | {name: i for i, name in enumerate(others, last + 1)}

    def _made(self) -> dict[str, int]:
        """Return the number in the name of each file named as vox names a track."""
        matches = (_MADE_TRACK.fullmatch(file.name) for file in self.files)
        return {match[0]: int(match[1]) for match in matches if match}

    @staticmethod
    def _commonest(values: Iterable[str]) -> str:
        """Return the most common value; empty when every file lacks it."""
        ranked = Counter(filter(None, values)).most_common(1)
        return ranked[0][0] if ranked else ""
