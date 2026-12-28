"""An album that is only a folder of MP3s, described by their ID3 tags.

vox did not make such a folder and never writes to it: there is no manifest, so
the album's name, genre and track order are worked out from the files each time
they change.
"""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, NoReturn, Self, final

from mutagen.id3 import TCON, TextFrame

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_manifest import AlbumManifest, ManifestDraft
from punt_vox.daemon.programs.album_tags import AlbumTags, PromptFingerprint
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.short_title import printable_words
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable
    from pathlib import Path

    from mutagen.id3 import ID3
    from mutagen.mp3 import MP3

    from punt_vox.daemon.programs.catalog_rescan import ManifestStamp
    from punt_vox.daemon.programs.part import Part

__all__ = [
    "PLAIN_REFUSAL",
    "UNPROMPTED",
    "FileStamp",
    "PlainAlbum",
    "PlainPartStore",
    "PlainTrack",
]

PLAIN_REFUSAL: Final = (
    "it is a folder of MP3 files that vox did not make; vox plays it but never"
    " changes it"
)
"""Why vox adds no track to a plain album and does not remove one."""

UNPROMPTED: Final = PromptFingerprint("0")
"""The fingerprint of an album made from no prompts; no prompt set hashes to it."""

# Longer than the six digits vox gives its own albums, so the two never collide.
_ID_CHARS: Final = 10

# A file's modification and change times, its size and its inode.
type FileStamp = tuple[int, int, int, int]


@final
@dataclass(frozen=True, slots=True)
class PlainTrack:
    """One MP3 of a plain album: what its tags say of the album and its place in it.

    A track that is not ``is_readable`` is a file named like an MP3 that is not one.
    """

    file: str
    stamp: FileStamp
    is_readable: bool = True
    album: str = ""
    genre: str = ""
    disc: int = 1
    number: int | None = None  # None: the file has no track number
    length_ms: int = 0

    @classmethod
    def of(cls, file: str, stamp: FileStamp, audio: MP3) -> Self:
        """Describe ``file`` from the tags and the length ``audio`` holds."""
        tags = audio.tags
        length_ms = round(audio.info.length * 1000)
        if tags is None:
            return cls(file, stamp, length_ms=length_ms)
        return cls(
            file,
            stamp,
            album=cls._text(tags, "TALB"),
            genre=cls._genre(tags),
            disc=cls._number(tags, "TPOS") or 1,
            number=cls._number(tags, "TRCK"),
            length_ms=length_ms,
        )

    @property
    def position(self) -> tuple[int, bool, int, str]:
        """Return the sort key: disc, then track number, then file name.

        A file with no track number comes after the numbered ones of its disc.
        """
        return (self.disc, self.number is None, self.number or 0, self.file)

    @staticmethod
    def _text(tags: ID3, frame_id: str) -> str:
        """Return a text frame's first value on one line of printable characters."""
        frames = [f for f in tags.getall(frame_id) if isinstance(f, TextFrame)]
        value = str(frames[0]).partition("\0")[0] if frames else ""
        return " ".join(printable_words(value))

    @classmethod
    def _number(cls, tags: ID3, frame_id: str) -> int | None:
        """Return the ``3`` of ``3/12``, or ``None`` for a value that is no number."""
        value = cls._text(tags, frame_id).partition("/")[0].strip()
        return int(value) if value.isascii() and value.isdecimal() else None

    @staticmethod
    def _genre(tags: ID3) -> str:
        """Return the first genre, a numeric one as its name; empty without one."""
        genres = [
            g for f in tags.getall("TCON") if isinstance(f, TCON) for g in f.genres
        ]
        return " ".join(printable_words(genres[0])) if genres else ""


@final
@dataclass(frozen=True, slots=True)
class PlainAlbum:
    """The readable MP3s of one folder, as an album the catalog can hold.

    The id is a hash of the folder's name, so it is the same after a restart and
    on another machine with the same folder, and nothing is written to keep it. A
    renamed folder is therefore a new album with a new id.
    """

    folder: str
    stamp: ManifestStamp
    manifest: AlbumManifest

    @classmethod
    def of(cls, folder: str, tracks: Iterable[PlainTrack]) -> Self:
        """Describe ``folder`` from its readable ``tracks``, of which there is one."""
        ordered = sorted(tracks, key=lambda track: track.position)
        newest = max(track.stamp[0] for track in ordered)
        name = cls._commonest(track.album for track in ordered)
        draft = ManifestDraft(
            album_id=cls.id_of(folder),
            tags=AlbumTags(
                style=cls._commonest(track.genre for track in ordered),
                vibe="",
                name=name or " ".join(printable_words(folder)),
            ),
            fingerprint=UNPROMPTED,
            parts=tuple(
                PartEntry(n, track.file, PartStatus.READY, duration_ms=track.length_ms)
                for n, track in enumerate(ordered, start=1)
            ),
        )
        return cls(
            folder=folder,
            stamp=(newest, len(ordered), hash(tuple(ordered))),
            manifest=AlbumManifest(draft, datetime.fromtimestamp(newest / 1e9, UTC)),
        )

    @staticmethod
    def id_of(folder: str) -> AlbumId:
        """Return the id of the plain album in ``folder``."""
        digest = hashlib.sha256(os.fsencode(folder)).hexdigest()
        return AlbumId(digest[:_ID_CHARS])

    @staticmethod
    def _commonest(values: Iterable[str]) -> str:
        """Return the most common non-empty value, the earliest on a tie, or empty."""
        ranked = Counter(filter(None, values)).most_common(1)
        return ranked[0][0] if ranked else ""


@final
class PlainPartStore:
    """A plain album opened for reading; every write is refused."""

    __slots__ = ("_manifest",)
    _manifest: AlbumManifest

    def __new__(cls, album: PlainAlbum, present: Collection[str]) -> Self:
        """Open ``album`` with those of its tracks whose files are ``present``.

        A track keeps its index when an earlier one's file has gone.

        Raises:
            AlbumNotFoundError: If none of its files is present.
        """
        saved = album.manifest
        parts = tuple(entry for entry in saved.parts if entry.file in present)
        if not parts:
            raise AlbumNotFoundError(f"no MP3 files in folder {album.folder!r}")
        self = super().__new__(cls)
        self._manifest = AlbumManifest(
            ManifestDraft(
                album_id=saved.id,
                tags=saved.tags,
                fingerprint=saved.prompt_fingerprint,
                parts=parts,
            ),
            saved.created,
        )
        return self

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the album's tracks in order."""
        return self._manifest.ready_parts()

    def next_index(self) -> int:
        """Return the index after the last track's."""
        return self._manifest.next_index()

    def manifest(self) -> AlbumManifest:
        """Return the album as its tags describe it."""
        return self._manifest

    def write_target(self, index: int) -> Path:
        """Refuse to name a file to write.

        Raises:
            ValueError: Always; vox never writes to the folder.
        """
        self._refuse(f"track {index}")

    def record(self, entry: PartEntry) -> None:
        """Refuse to record a track.

        Raises:
            ValueError: Always; vox never writes to the folder.
        """
        self._refuse(entry.file)

    def prepare(self) -> None:
        """Refuse to prepare the folder for a write.

        Raises:
            ValueError: Always; vox never writes to the folder.
        """
        self._refuse("a track")

    def _refuse(self, what: str) -> NoReturn:
        name = self._manifest.tags.name
        raise ValueError(f"cannot add {what} to {name!r}: {PLAIN_REFUSAL}")
