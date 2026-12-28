"""Tests for what is read out of real mp3 files."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mutagen import MutagenError

from punt_vox.daemon.programs.audio_file import AUDIO_FAULTS, AudioLength, AudioTags

from .audio_files import JPEG, write_audio

if TYPE_CHECKING:
    from pathlib import Path


def test_name_tempo_key_and_cover(tmp_path: Path) -> None:
    path = write_audio(
        tmp_path / "002.mp3", title="Dreamwave", bpm="100", key="C", pictures=(JPEG,)
    )
    assert AudioTags.of(path) == AudioTags("Dreamwave", "100 BPM, C major", (JPEG,))


@pytest.mark.parametrize(
    ("bpm", "key", "shown"),
    [
        ("100", None, "100 BPM"),
        (None, "D Dorian", "D Dorian"),
        ("120.50", "F#m", "120 BPM, F-sharp minor"),
        ("0", None, ""),
        ("fast", "Bb", "B-flat major"),
        (None, None, ""),
    ],
)
def test_tempo_and_key_as_shown(
    tmp_path: Path, bpm: str | None, key: str | None, shown: str
) -> None:
    path = write_audio(tmp_path / "001.mp3", bpm=bpm, key=key)
    assert AudioTags.of(path).tempo_and_key == shown


def test_a_file_without_tags_is_no_fault(tmp_path: Path) -> None:
    path = tmp_path / "001.mp3"
    path.write_bytes(b"\xff\xfb" + bytes(400))
    assert AudioTags.of(path) == AudioTags()


def test_a_title_is_one_line_of_printable_text(tmp_path: Path) -> None:
    path = write_audio(tmp_path / "001.mp3", title=" Night\n\tDrive\x07 ")
    assert AudioTags.of(path).title == "Night Drive"


def test_a_picture_that_is_not_the_front_cover_is_ignored(tmp_path: Path) -> None:
    path = write_audio(tmp_path / "001.mp3", pictures=(JPEG,), picture_type=8)
    assert AudioTags.of(path).pictures == ()


def test_the_length_is_read_from_the_audio(tmp_path: Path) -> None:
    path = write_audio(tmp_path / "001.mp3", ms=3_000, title="Reel", pictures=(JPEG,))
    assert AudioLength(path).read() == pytest.approx(3_000, abs=60)


def test_a_file_that_is_no_audio_has_no_length(tmp_path: Path) -> None:
    path = tmp_path / "001.mp3"
    path.write_bytes(b"audio")
    with pytest.raises(MutagenError):
        AudioLength(path).read()


@pytest.mark.parametrize("cut", [11, 40, 200, 2_000])
def test_a_damaged_file_raises_only_the_named_faults(tmp_path: Path, cut: int) -> None:
    path = write_audio(tmp_path / "001.mp3", title="Reel", pictures=(JPEG * 20,))
    whole = path.read_bytes()
    path.write_bytes(whole[:cut])
    try:
        AudioTags.of(path)
        AudioLength(path).read()
    except AUDIO_FAULTS:
        return
