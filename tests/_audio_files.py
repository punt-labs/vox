"""Real mp3 files with real ID3 tags, for the tests that read them back."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from mutagen.id3 import APIC, ID3, TBPM, TIT2, TKEY
from pydub import AudioSegment

from punt_vox.daemon.programs.mp3_file import write_tags
from punt_vox.daemon.programs.part import Part

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.producer import PartSpec

__all__ = ["JPEG", "PNG", "SilentProducer", "write_audio"]

JPEG: Final = b"\xff\xd8\xff\xe0" + b"jpeg picture" * 20
PNG: Final = b"\x89PNG\r\n\x1a\n" + b"png picture" * 20


def write_audio(
    path: Path,
    *,
    ms: int = 1_000,
    title: str | None = None,
    bpm: str | None = None,
    key: str | None = None,
    pictures: tuple[bytes, ...] = (),
    picture_type: int = 3,
) -> Path:
    """Write ``ms`` of encoded silence with the given frames, and no others."""
    AudioSegment.silent(duration=ms, frame_rate=44_100).export(str(path), format="mp3")
    tags = ID3()
    frames = ((TIT2, title), (TBPM, bpm), (TKEY, key))
    for frame, value in frames:
        if value is not None:
            tags.add(frame(encoding=3, text=[value]))
    for n, data in enumerate(pictures):
        tags.add(
            APIC(
                encoding=3, mime="image/jpeg", type=picture_type, desc=str(n), data=data
            )
        )
    tags.save(path)
    return path


@final
class SilentProducer:
    """Make each track as a real tagged mp3 of ``ms`` milliseconds of silence."""

    __slots__ = ("_ms",)
    _ms: int

    def __new__(cls, ms: int = 1_000) -> Self:
        self = super().__new__(cls)
        self._ms = ms
        return self

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        write_audio(target, ms=self._ms)
        write_tags(spec.tags, target)
        return Part(target.name, spec.index)
