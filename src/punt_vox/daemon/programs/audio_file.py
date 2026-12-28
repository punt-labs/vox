"""What an mp3 says of itself: its ID3 tags and pictures, and its length."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final

from mutagen import MutagenError
from mutagen.id3 import APIC, ID3, TCON, ID3NoHeaderError, TextFrame
from mutagen.mp3 import MP3

from punt_vox.daemon.programs.musical_key import MusicalKey
from punt_vox.daemon.programs.short_title import printable_words

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["AUDIO_FAULTS", "AudioLength", "AudioTags"]

logger = logging.getLogger(__name__)

AUDIO_FAULTS: Final = (MutagenError, OSError, ValueError)
"""What reading a file raises: damaged tags or audio, the disk, or a refused name."""

_FRONT_COVER: Final = 3  # the ID3 picture type a player shows for the track


@final
@dataclass(frozen=True, slots=True)
class AudioTags:
    """The ID3 frames a player shows; a frame the file lacks is empty, or zero.

    ``tempo_and_key`` is display text: ``100 BPM, C major``. ``pictures`` are the
    front covers as stored, unchecked.
    """

    title: str = ""
    tempo_and_key: str = ""
    pictures: tuple[bytes, ...] = ()
    album: str = ""
    genre: str = ""
    disc: int = 0
    track: int = 0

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
        shown = (cls._tempo(cls._text(tags, "TBPM")), cls._key(cls._text(tags, "TKEY")))
        return cls(
            title=cls._text(tags, "TIT2"),
            tempo_and_key=", ".join(filter(None, shown)),
            pictures=tuple(
                frame.data
                for frame in tags.getall("APIC")
                if isinstance(frame, APIC) and frame.type == _FRONT_COVER
            ),
            album=cls._text(tags, "TALB"),
            genre=cls._genre(tags),
            disc=cls._number(cls._text(tags, "TPOS")),
            track=cls._number(cls._text(tags, "TRCK")),
        )

    @staticmethod
    def _genre(tags: ID3) -> str:
        """Return the first genre, a numeric one by its name."""
        genres = [
            g for f in tags.getall("TCON") if isinstance(f, TCON) for g in f.genres
        ]
        return " ".join(printable_words(genres[0])) if genres else ""

    @staticmethod
    def _number(value: str) -> int:
        """Return the position in ``3`` or ``3/12``; zero for anything else."""
        head = value.partition("/")[0].strip()
        return int(head) if head.isdecimal() else 0

    @staticmethod
    def _text(tags: ID3, frame_id: str) -> str:
        """Return a text frame's first value on one line of printable characters."""
        frames = [f for f in tags.getall(frame_id) if isinstance(f, TextFrame)]
        values = str(frames[0]).split("\0") if frames else [""]
        return " ".join(printable_words(values[0]))

    @staticmethod
    def _tempo(value: str) -> str:
        """Return the tempo as shown; a value that is no positive number is none."""
        whole = value.partition(".")[0]
        if not whole.isdecimal() or int(whole) == 0:
            return ""
        return f"{int(whole)} BPM"

    @staticmethod
    def _key(value: str) -> str:
        """Return the key in words; a value in no ID3 form is already words."""
        key = MusicalKey.from_id3(value)
        return value if key is None else key.words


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
