"""Read and write an mp3's ID3 tags, and read the length of its audio."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final

from mutagen import MutagenError
from mutagen.id3 import (
    APIC,
    ID3,
    TALB,
    TBPM,
    TCON,
    TIT2,
    TKEY,
    TPE1,
    TPE2,
    TRCK,
    TXXX,
    ID3NoHeaderError,
    TextFrame,
)
from mutagen.mp3 import MP3

from punt_vox.core.types.programs.track_origin import BasedOn, TrackOrigin
from punt_vox.daemon.programs.audio_tags import AudioTags, Picture
from punt_vox.daemon.programs.musical_key import MusicalKey

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.part_tags import PartTags

__all__ = [
    "AUDIO_FAULTS",
    "read_length",
    "read_tags",
    "readable_tags",
    "recorded_length",
    "write_tags",
]

logger = logging.getLogger(__name__)

AUDIO_FAULTS: Final = (MutagenError, OSError, ValueError)
"""What reading a file raises: damaged tags or audio, the disk, or a refused name."""

_ARTIST: Final = "vox"  # the artist and album artist of every track vox makes
_FRONT_COVER: Final = 3  # the ID3 picture type a player shows for the track
_LINK: Final = "-->"  # in place of a mime type: the frame holds a URL, not a picture
# What describes each TXXX frame of a track vox made: its complete prompt, then the
# fields of its origin.
_PROMPT: Final = "vox prompt"
_BASE_PROMPT: Final = "vox base prompt"
_STYLE: Final = "vox style"
_MOOD: Final = "vox mood"
_MODEL: Final = "vox model"
_DATE: Final = "vox date"
_REQUEST: Final = "vox request"
_SOURCE_ID: Final = "vox based on id"
_SOURCE_ALBUM: Final = "vox based on album"
_SOURCE_TRACK: Final = "vox based on track"
_SOURCE_TITLE: Final = "vox based on title"
_UTF8: Final = 3  # ID3 text-encoding byte for UTF-8 (mutagen Encoding.UTF8)


def read_tags(path: Path) -> AudioTags:
    """Return the tags of the file at ``path``; none is no fault.

    Raises:
        MutagenError: If the tags are damaged.
        OSError: If the file cannot be read.
    """
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        return AudioTags()
    bpm = _text(tags, "TBPM")
    key = _text(tags, "TKEY")
    id3_key = MusicalKey.from_id3(key)
    return AudioTags(
        title=_text(tags, "TIT2"),
        # Taggers write 0 for a tempo they do not know.
        tempo=f"{bpm} BPM" if bpm not in {"", "0"} else "",
        key=key if id3_key is None else id3_key.words,
        cover=_cover(tags),
        album=_text(tags, "TALB"),
        genre=_genre(tags),
        disc=_number(_text(tags, "TPOS")),
        track=_number(_text(tags, "TRCK")),
        prompt=_own(tags, _PROMPT),
        origin=_origin(tags),
    )


def readable_tags(path: Path) -> AudioTags:
    """Return the tags of the file at ``path``, or none, with the reason logged."""
    try:
        return read_tags(path)
    except AUDIO_FAULTS as exc:
        logger.warning("music: no tags read from %s: %s", path, exc)
        return AudioTags()


def write_tags(tags: PartTags, path: Path) -> None:
    """Write ``tags`` onto the mp3 at ``path`` as ID3v2 frames of UTF-8 text.

    Raises:
        OSError: If the file cannot be written.
    """
    frames = ID3()
    frames.add(TPE1(encoding=_UTF8, text=[_ARTIST]))
    frames.add(TPE2(encoding=_UTF8, text=[_ARTIST]))
    frames.add(TALB(encoding=_UTF8, text=[tags.album]))
    frames.add(TIT2(encoding=_UTF8, text=[tags.title]))
    frames.add(TCON(encoding=_UTF8, text=[tags.genre]))
    frames.add(TRCK(encoding=_UTF8, text=[f"{tags.index}/{tags.total}"]))
    if tags.bpm is not None:
        frames.add(TBPM(encoding=_UTF8, text=[str(tags.bpm)]))
    if tags.key:
        frames.add(TKEY(encoding=_UTF8, text=[tags.key]))
    for name, text in _own_frames(tags).items():
        if text:
            frames.add(TXXX(encoding=_UTF8, desc=name, text=[text]))
    try:
        frames.save(path)
    except MutagenError as exc:  # mutagen's wrapper around a disk error
        disk = exc.__context__
        if isinstance(disk, OSError):
            raise OSError(disk.errno, disk.strerror, disk.filename) from exc
        raise OSError(str(exc)) from exc


def read_length(path: Path) -> int:
    """Return the length of the audio in milliseconds, read from its header.

    Raises:
        MutagenError: If the file holds no mp3 audio.
        OSError: If the file cannot be read.
    """
    return round(MP3(path).info.length * 1000)


# None: the length could not be read, and the track is recorded without it.
def recorded_length(path: Path) -> int | None:
    """Return the length to record for a track just made.

    ``None``, with the reason logged, when it cannot be read: the track is paid
    for, so it is recorded without its length rather than lost.
    """
    try:
        return read_length(path)
    except AUDIO_FAULTS as exc:
        logger.warning("no length recorded for %s: %s", path.name, exc)
        return None


def _own_frames(tags: PartTags) -> dict[str, str]:
    """Return the text of each of vox's own frames; an empty one is not written."""
    origin, source = tags.origin, tags.origin.based_on
    return {
        _PROMPT: tags.prompt,
        _BASE_PROMPT: origin.base_prompt,
        _STYLE: origin.style,
        _MOOD: origin.mood,
        _MODEL: origin.model,
        _DATE: origin.date,
        _REQUEST: origin.user_request,
        _SOURCE_ID: source.id,
        _SOURCE_ALBUM: source.album,
        _SOURCE_TRACK: str(source.track or ""),
        _SOURCE_TITLE: source.title,
    }


def _origin(tags: ID3) -> TrackOrigin:
    """Return the record of how the track was made, as far as the file has one."""
    return TrackOrigin(
        base_prompt=_own(tags, _BASE_PROMPT),
        style=_own(tags, _STYLE),
        mood=_own(tags, _MOOD),
        model=_own(tags, _MODEL),
        date=_own(tags, _DATE),
        user_request=_own(tags, _REQUEST),
        based_on=BasedOn(
            _own(tags, _SOURCE_ID),
            _own(tags, _SOURCE_ALBUM),
            _number(_own(tags, _SOURCE_TRACK)),
            _own(tags, _SOURCE_TITLE),
        ),
    )


def _own(tags: ID3, name: str) -> str:
    """Return the text of one of vox's own frames."""
    return _text(tags, f"TXXX:{name}")


def _genre(tags: ID3) -> str:
    """Return the first genre, a numeric one by its name."""
    frames = [f for f in tags.getall("TCON") if isinstance(f, TCON)]
    genres = [genre for frame in frames for genre in frame.genres]
    return genres[0].strip() if genres else ""


def _number(value: str) -> int:
    """Return the position in ``3`` or ``3/12``; zero for anything else."""
    head = value.partition("/")[0].strip()
    return int(head) if head.isdecimal() else 0


def _text(tags: ID3, frame_id: str) -> str:
    """Return a text frame's first value."""
    frames = [f for f in tags.getall(frame_id) if isinstance(f, TextFrame)]
    return str(frames[0]).partition("\0")[0].strip() if frames else ""


def _cover(tags: ID3) -> Picture | None:  # None: the file has no picture
    """Return the front cover, else the first picture of any kind."""
    frames = [f for f in tags.getall("APIC") if isinstance(f, APIC) and f.mime != _LINK]
    frames.sort(key=lambda frame: frame.type != _FRONT_COVER)
    return Picture(frames[0].data, frames[0].mime) if frames else None
