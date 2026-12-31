"""Tests for joining and padding MP3 files."""

from __future__ import annotations

import io
import struct
import subprocess
from itertools import pairwise
from typing import TYPE_CHECKING

import pytest
from _host_tools import FFMPEG
from pydub import AudioSegment

from punt_vox.daemon._audio import MP3Assembly, stitch_audio

if TYPE_CHECKING:
    from pathlib import Path

TRAILING_SILENCE_MS = 150


def test_format_upgrade_resamples_the_entire_prefix(tmp_path: Path) -> None:
    first = tmp_path / "first.mp3"
    AudioSegment.silent(duration=100).export(str(first), format="mp3")
    pause = AudioSegment.silent(duration=73)
    stereo = AudioSegment(
        b"\x00\x01\x00\xff" * 1024, sample_width=2, frame_rate=44100, channels=2
    )
    expected = AudioSegment.from_mp3(first) + pause + stereo + pause

    assembly = MP3Assembly(first)
    assembly.append(pause)
    assembly.append(stereo)
    assembly.append(pause)
    combined = assembly.build()

    assert combined.raw_data == expected.raw_data
    assert combined.frame_rate == expected.frame_rate == 44100
    assert combined.channels == expected.channels == 2


def test_a_missing_first_segment_names_the_path(tmp_path: Path) -> None:
    missing = tmp_path / "absent.mp3"
    with pytest.raises(FileNotFoundError, match=r"absent\.mp3"):
        MP3Assembly(missing)


def test_a_missing_appended_segment_names_the_path(tmp_path: Path) -> None:
    first = tmp_path / "first.mp3"
    AudioSegment.silent(duration=50).export(str(first), format="mp3")
    assembly = MP3Assembly(first)
    with pytest.raises(FileNotFoundError, match=r"gone\.mp3"):
        assembly.append_file(tmp_path / "gone.mp3", AudioSegment.silent(duration=10))


class TestStitchAudio:
    def _write_fake_mp3(
        self, path: Path, source: str = "anullsrc=r=22050:cl=mono"
    ) -> None:
        """Write a short MP3 using ffmpeg."""
        subprocess.run(
            [
                FFMPEG,
                "-y",
                "-f",
                "lavfi",
                "-i",
                source,
                "-t",
                "0.1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "32k",
                str(path),
            ],
            capture_output=True,
            check=True,
        )

    def test_stitch_two_segments(self, tmp_path: Path) -> None:
        seg1 = tmp_path / "a.mp3"
        seg2 = tmp_path / "b.mp3"
        self._write_fake_mp3(seg1)
        self._write_fake_mp3(seg2)
        out = tmp_path / "stitched.mp3"

        stitch_audio([seg1, seg2], out, pause_ms=200)

        assert out.exists()
        assert out.stat().st_size > seg1.stat().st_size

    @pytest.mark.parametrize("mode", ["pad", "stitch"])
    def test_final_audio_fades_into_silence(self, tmp_path: Path, mode: str) -> None:
        source = tmp_path / "source.mp3"
        self._write_fake_mp3(source, "sine=frequency=313:sample_rate=44100")
        before = AudioSegment.from_mp3(source)
        out = tmp_path / "out.mp3"

        if mode == "pad":
            MP3Assembly(source).export_padded(out)
        else:
            stitch_audio([source], out)

        after = AudioSegment.from_mp3(out)
        junction = len(before.raw_data)
        start = junction - (before.frame_rate * 25 // 1000) * before.sample_width
        end = junction + (before.frame_rate * 5 // 1000) * before.sample_width
        window = after.raw_data[start:end]
        samples = [value for (value,) in struct.iter_unpack("<h", window)]
        assert max(abs(b - a) for a, b in pairwise(samples)) < 200
        assert len(after) == len(before) + TRAILING_SILENCE_MS
        assert not any(after[-100:].raw_data)

    def test_stitch_preserves_mixed_format_output_with_linear_copy_work(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        low = tmp_path / "low.mp3"
        high = tmp_path / "high.mp3"
        self._write_fake_mp3(low, "sine=frequency=440:sample_rate=8000")
        self._write_fake_mp3(high, "sine=frequency=880:sample_rate=44100")
        segments = [low] * 8 + [high, low]
        pause = AudioSegment.silent(duration=73)
        expected = AudioSegment.from_mp3(low)
        for path in segments[1:]:
            expected = expected + pause + AudioSegment.from_mp3(path)
        tail = AudioSegment.silent(
            duration=TRAILING_SILENCE_MS, frame_rate=expected.frame_rate
        )
        expected = expected.fade_out(20) + tail
        reference = io.BytesIO()
        expected.export(reference, format="mp3")

        copied_ms = 0
        add = AudioSegment.__add__

        def count_add(left: AudioSegment, right: AudioSegment) -> AudioSegment:
            nonlocal copied_ms
            copied_ms += len(left) + len(right)
            return add(left, right)

        monkeypatch.setattr(AudioSegment, "__add__", count_add)
        out = tmp_path / "stitched.mp3"
        stitch_audio(segments, out, pause_ms=73)

        assert out.read_bytes() == reference.getvalue()
        assert copied_ms <= 2 * len(expected)

    def test_stitch_single_segment(self, tmp_path: Path) -> None:
        seg = tmp_path / "a.mp3"
        self._write_fake_mp3(seg)
        out = tmp_path / "stitched.mp3"

        stitch_audio([seg], out, pause_ms=0)

        assert out.exists()

    def test_stitch_empty_raises(self, tmp_path: Path) -> None:
        out = tmp_path / "stitched.mp3"
        with pytest.raises(ValueError, match="must not be empty"):
            stitch_audio([], out)

    def test_stitch_missing_file_raises(self, tmp_path: Path) -> None:
        out = tmp_path / "stitched.mp3"
        missing = tmp_path / "nonexistent.mp3"
        with pytest.raises(FileNotFoundError, match=r"nonexistent\.mp3"):
            stitch_audio([missing], out)

    def test_stitch_creates_parent_dirs(self, tmp_path: Path) -> None:
        seg = tmp_path / "a.mp3"
        self._write_fake_mp3(seg)
        out = tmp_path / "nested" / "dir" / "stitched.mp3"

        stitch_audio([seg], out)

        assert out.exists()

    def test_stitch_appends_trailing_silence(self, tmp_path: Path) -> None:
        seg = tmp_path / "a.mp3"
        self._write_fake_mp3(seg)
        original_audio = AudioSegment.from_mp3(str(seg))
        original_ms = len(original_audio)

        out = tmp_path / "stitched.mp3"
        stitch_audio([seg], out, pause_ms=0)

        stitched = AudioSegment.from_mp3(str(out))
        stitched_ms = len(stitched)
        # Stitched file should be longer by ~TRAILING_SILENCE_MS.
        # Allow 50ms tolerance for MP3 frame alignment.
        assert stitched_ms >= original_ms + TRAILING_SILENCE_MS - 50
