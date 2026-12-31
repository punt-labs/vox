"""The ID3 tags written onto a generated Part's mp3 -- its player-facing metadata.

A music player reads these ID3v2 frames to group and label tracks; without them
every Part imports as "Unknown Artist / Unknown Album" with its bare ``NNN``
filename as the title. :class:`PartTags` is the value object one Part carries
from the authoring seam -- where the variation, album name, and style are known --
to the write that lands right after the audio bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from mutagen import MutagenError
from mutagen.id3 import ID3, TALB, TBPM, TCON, TIT2, TKEY, TPE1, TPE2, TRCK

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.audio_file import AudioTags

__all__ = ["PartTags"]

_ARTIST = "vox"
_UTF8 = 3  # ID3 text-encoding byte for UTF-8 (mutagen Encoding.UTF8).


@final
@dataclass(frozen=True, slots=True)
class PartTags:
    """The ID3v2 frames one generated Part carries to its mp3 on disk.

    ``title`` is the Part's short name; ``album`` is the Program name; ``genre`` is
    its style; ``index``/``total`` render the ``TRCK`` position (``1/12``). ``key``
    is in the ``TKEY`` form (``Am``), or words where ID3 has none. An unknown tempo
    or key writes no frame. Artist and album artist are always ``vox`` -- the fixed
    identity of every generated pool.
    """

    title: str
    album: str
    genre: str
    index: int
    total: int
    bpm: int | None = None  # None when the prompt gives no single tempo
    key: str = ""

    def are_in(self, found: AudioTags) -> bool:
        """Return whether a file with the tags ``found`` is the Part these are for."""
        return (found.artist, found.album, found.title, found.track) == (
            _ARTIST,
            self.album,
            self.title,
            self.index,
        )

    def write_to(self, path: Path) -> None:
        """Write these ID3v2 frames onto the mp3 at ``path`` (UTF-8 text).

        Raises:
            OSError: If the file cannot be written.
        """
        tags = ID3()
        tags.add(TPE1(encoding=_UTF8, text=[_ARTIST]))
        tags.add(TPE2(encoding=_UTF8, text=[_ARTIST]))
        tags.add(TALB(encoding=_UTF8, text=[self.album]))
        tags.add(TIT2(encoding=_UTF8, text=[self.title]))
        tags.add(TCON(encoding=_UTF8, text=[self.genre]))
        tags.add(TRCK(encoding=_UTF8, text=[f"{self.index}/{self.total}"]))
        if self.bpm is not None:
            tags.add(TBPM(encoding=_UTF8, text=[str(self.bpm)]))
        if self.key:
            tags.add(TKEY(encoding=_UTF8, text=[self.key]))
        try:
            tags.save(path)
        except MutagenError as exc:  # mutagen's wrapper around a disk error
            disk = exc.__context__
            if isinstance(disk, OSError):
                raise OSError(disk.errno, disk.strerror, disk.filename) from exc
            raise OSError(str(exc)) from exc
