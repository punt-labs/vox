"""The tags a generated Part carries to its mp3 -- its player-facing metadata.

A music player groups and labels tracks by these; without them every Part imports
as "Unknown Artist / Unknown Album" with its bare ``NNN`` filename as the title.
:class:`PartTags` is what one Part carries from ``AlbumRequest``, where the
variation, album name, and style are known, to ``write_tags``, which runs right
after the audio bytes are written.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Self, final

from punt_vox.core.types.programs.track_origin import NO_ORIGIN, TrackOrigin

__all__ = ["PartTags"]


@final
@dataclass(frozen=True, slots=True)
class PartTags:
    """What one generated Part's mp3 says of itself.

    ``title`` is the Part's short name; ``album`` is the Program name; ``genre`` is
    its style; ``index``/``total`` are its position (``1/12``). ``key`` is in the
    ID3 form (``Am``), or words where ID3 has none. An unknown tempo or key is left
    out of the file. ``prompt`` is what the Part was made from: by it a file is
    known as paid for, though no manifest lists it. ``origin`` is the rest of how it
    was made.
    """

    title: str
    album: str
    genre: str
    index: int
    total: int
    bpm: int | None = None  # None when the prompt gives no single tempo
    key: str = ""
    prompt: str = ""
    origin: TrackOrigin = NO_ORIGIN

    def made_by(self, model: str) -> Self:
        """Return the same tags, with ``model`` in the record."""
        return replace(self, origin=replace(self.origin, model=model))
