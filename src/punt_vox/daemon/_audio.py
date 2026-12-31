"""Decode, join and pad MP3 files."""

from __future__ import annotations

import logging
import warnings
from typing import TYPE_CHECKING, Self, final

# pydub 0.25.1 uses unescaped parentheses in regex strings (utils.py lines
# 300, 301, 310, 314) which emit SyntaxWarning on Python 3.13 during bytecode
# compilation. This is an upstream bug; filter before importing pydub.
# Must match on message, not module — compile-time warnings ignore module filters.
warnings.filterwarnings(
    "ignore", category=SyntaxWarning, message=r"invalid escape sequence"
)
from pydub import AudioSegment as AudioSegment  # noqa: E402

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

_TRAILING_SILENCE_MS = 150
_TAIL_FADE_MS = 20


@final
class MP3Assembly:
    """Stitch MP3 segments into one stream in the first segment's format.

    PCM is collected as raw chunks and joined once, so appending N segments
    costs one concatenation rather than N.
    """

    _head: AudioSegment
    _chunks: list[bytes]

    def __new__(cls, path: Path) -> Self:
        """Start the assembly from the MP3 at *path*; raise if it is missing."""
        first = cls._read_segment(path)
        self = super().__new__(cls)
        self._head = first
        self._chunks = [first.raw_data]
        return self

    def append(self, segment: AudioSegment) -> None:
        """Append *segment*, converted to the format assembled so far."""
        head = self._head
        if (
            segment.channels > head.channels
            or segment.frame_rate > head.frame_rate
            or segment.sample_width > head.sample_width
        ):
            # Resample the prefix as one stream, just as pydub append does.
            # The format only grows, and MP3 has a fixed set of formats.
            self._head = self.build() + segment
            self._chunks = [self._head.raw_data]
        else:
            converted = (
                segment.set_channels(head.channels)
                .set_frame_rate(head.frame_rate)
                .set_sample_width(head.sample_width)
            )
            self._chunks.append(converted.raw_data)

    def append_file(self, path: Path, pause: AudioSegment) -> None:
        """Append *pause*, then the MP3 at *path*."""
        segment = self._read_segment(path)
        self.append(pause)
        self.append(segment)

    def build(self) -> AudioSegment:
        """Return the assembled audio as one segment."""
        return AudioSegment(
            b"".join(self._chunks),
            sample_width=self._head.sample_width,
            frame_rate=self._head.frame_rate,
            channels=self._head.channels,
        )

    def export_padded(self, output_path: Path) -> None:
        """Fade the speech tail before appending the playback guard silence."""
        audio = self.build()
        fade_ms = min(len(audio), _TAIL_FADE_MS)
        faded = audio.fade_out(fade_ms) if fade_ms else audio
        tail = AudioSegment.silent(
            duration=_TRAILING_SILENCE_MS, frame_rate=self._head.frame_rate
        )
        (faded + tail).export(str(output_path), format="mp3")

    @staticmethod
    def _read_segment(path: Path) -> AudioSegment:
        """Decode the MP3 at *path*; pydub's open raises FileNotFoundError naming it."""
        return AudioSegment.from_mp3(str(path))


def stitch_audio(segments: list[Path], output_path: Path, pause_ms: int = 500) -> None:
    """Join MP3 files with silence between them, and pad the end for playback.

    One segment is only padded, and may be the output file itself.

    Args:
        segments: The files to join, in order.
        output_path: Where to write the result; its folder is created.
        pause_ms: Silence between segments, in milliseconds.

    Raises:
        FileNotFoundError: If a segment does not exist.
        ValueError: If there are no segments.
    """
    if not segments:
        raise ValueError("segments must not be empty")

    silence = AudioSegment.silent(duration=pause_ms)
    paths = iter(segments)
    combined = MP3Assembly(next(paths))
    for path in paths:
        combined.append_file(path, silence)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    combined.export_padded(output_path)
    if len(segments) > 1:
        logger.info("Stitched %d segments → %s", len(segments), output_path)
