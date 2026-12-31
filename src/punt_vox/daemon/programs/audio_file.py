"""What an mp3 says of itself: its ID3 tags and cover, and its length."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final

from mutagen import MutagenError
from mutagen.id3 import APIC, ID3, TCON, ID3NoHeaderError, TextFrame
from mutagen.mp3 import MP3

from punt_vox.daemon.programs.musical_key import MusicalKey

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["AUDIO_FAULTS", "PROMPT_FRAME", "AudioLength", "AudioTags", "Picture"]

logger = logging.getLogger(__name__)

AUDIO_FAULTS: Final = (MutagenError, OSError, ValueError)
"""What reading a file raises: damaged tags or audio, the disk, or a refused name."""

PROMPT_FRAME: Final = "vox prompt"
"""The description of the ``TXXX`` frame that holds the prompt vox made a track from."""

_FRONT_COVER: Final = 3  # the ID3 picture type a player shows for the track
_LINK: Final = "-->"  # in place of a mime type: the frame holds a URL, not a picture


@final
@dataclass(frozen=True, slots=True)
class Picture:
    """A picture as an ``APIC`` frame holds it."""

    data: bytes
    mime: str


@final
@dataclass(frozen=True, slots=True)
class AudioTags:
    """The ID3 frames a player shows; a text frame the file lacks is empty.

    ``tempo`` and ``key`` are display text: ``100 BPM``, ``A minor``. A disc or
    track number the file lacks is zero. Only a track vox made has a ``prompt``.
    """

    title: str = ""
    tempo: str = ""
    key: str = ""
    cover: Picture | None = None  # None when the file carries no picture
    album: str = ""
    genre: str = ""
    disc: int = 0
    track: int = 0
    prompt: str = ""

    @classmethod
    def of(cls, path: Path) -> Self:
        """Read the tags of the file at ``path``; none is no fault.

        Raises:
            MutagenError: If the tags are damaged.
            OSError: If the file cannot be read.
        """
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            return cls()
        bpm = cls._text(tags, "TBPM")
        key = cls._text(tags, "TKEY")
        id3_key = MusicalKey.from_id3(key)
        return cls(
            title=cls._text(tags, "TIT2"),
            # Taggers write 0 for a tempo they do not know.
            tempo=f"{bpm} BPM" if bpm not in {"", "0"} else "",
            key=key if id3_key is None else id3_key.words,
            cover=cls._cover(tags),
            album=cls._text(tags, "TALB"),
            genre=cls._genre(tags),
            disc=cls._number(cls._text(tags, "TPOS")),
            track=cls._number(cls._text(tags, "TRCK")),
            prompt=cls._text(tags, f"TXXX:{PROMPT_FRAME}"),
        )

    @classmethod
    def readable(cls, path: Path) -> Self:
        """Return the tags of the file, or none, with the reason logged."""
        try:
            return cls.of(path)
        except AUDIO_FAULTS as exc:
            logger.warning("music: no tags read from %s: %s", path, exc)
            return cls()

    def track_title(self, file: str, index: int) -> str:
        """Return the title to show; one that is only the file's name is no title."""
        nameless = self.title in {"", file, file.partition(".")[0]}
        return f"Track {index}" if nameless else self.title

    @staticmethod
    def _genre(tags: ID3) -> str:
        """Return the first genre, a numeric one by its name."""
        frames = [f for f in tags.getall("TCON") if isinstance(f, TCON)]
        genres = [genre for frame in frames for genre in frame.genres]
        return genres[0].strip() if genres else ""

    @staticmethod
    def _number(value: str) -> int:
        """Return the position in ``3`` or ``3/12``; zero for anything else."""
        head = value.partition("/")[0].strip()
        return int(head) if head.isdecimal() else 0

    @staticmethod
    def _text(tags: ID3, frame_id: str) -> str:
        """Return a text frame's first value."""
        frames = [f for f in tags.getall(frame_id) if isinstance(f, TextFrame)]
        return str(frames[0]).partition("\0")[0].strip() if frames else ""

    @staticmethod
    def _cover(tags: ID3) -> Picture | None:  # None: the file has no picture
        """Return the front cover, else the first picture of any kind."""
        frames = [
            f for f in tags.getall("APIC") if isinstance(f, APIC) and f.mime != _LINK
        ]
        frames.sort(key=lambda frame: frame.type != _FRONT_COVER)
        return Picture(frames[0].data, frames[0].mime) if frames else None


@final
@dataclass(frozen=True, slots=True)
class AudioLength:
    """How long the audio in one file plays."""

    path: Path

    def read(self) -> int:
        """Return the length in milliseconds, read from the audio header.

        Raises:
            MutagenError: If the file holds no mp3 audio.
            OSError: If the file cannot be read.
        """
        return round(MP3(self.path).info.length * 1000)

    def recorded(self) -> int | None:
        """Return the length to record for a track just made.

        ``None``, with the reason logged, when it cannot be read: the track is paid
        for, so it is recorded without its length rather than lost.
        """
        try:
            return self.read()
        except AUDIO_FAULTS as exc:
            logger.warning("no length recorded for %s: %s", self.path.name, exc)
            return None
