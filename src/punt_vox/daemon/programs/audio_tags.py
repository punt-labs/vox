"""What an mp3 says of itself: the tags and the cover a player shows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import final

from punt_vox.core.types.programs.track_origin import NO_ORIGIN, TrackOrigin

__all__ = ["AudioTags", "Picture"]


@final
@dataclass(frozen=True, slots=True)
class Picture:
    """A picture carried in an audio file: its bytes and their mime type."""

    data: bytes
    mime: str


@final
@dataclass(frozen=True, slots=True)
class AudioTags:
    """The tags a player shows; a text the file lacks is empty.

    ``tempo`` and ``key`` are display text: ``100 BPM``, ``A minor``. A disc or
    track number the file lacks is zero. Only a track vox made has a ``prompt`` and
    an ``origin``, the record of how it was made.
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
    origin: TrackOrigin = NO_ORIGIN

    def track_title(self, file: str, index: int) -> str:
        """Return the title to show: the one given, or the track's number."""
        return self.given_title(file, index) or self._stand_in(index)

    def given_title(self, file: str, index: int) -> str:
        """Return the title, or ``""`` for one that only repeats the file or number."""
        nameless = {file, file.partition(".")[0], self._stand_in(index)}
        return "" if self.title in nameless else self.title

    @staticmethod
    def _stand_in(index: int) -> str:
        return f"Track {index}"
