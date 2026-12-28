"""Tests for what is read out of real mp3 files."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from _audio_files import JPEG, write_audio
from mutagen import MutagenError
from mutagen.id3 import APIC, ID3

from punt_vox.daemon.programs.audio_file import (
    AUDIO_FAULTS,
    AudioLength,
    AudioTags,
    Picture,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_name_tempo_key_and_cover(tmp_path: Path) -> None:
    path = write_audio(
        tmp_path / "002.mp3", title="Dreamwave", bpm="100", key="C", pictures=(JPEG,)
    )
    assert AudioTags.of(path) == AudioTags(
        "Dreamwave", "100 BPM", "C major", Picture(JPEG, "image/jpeg")
    )


@pytest.mark.parametrize(
    ("bpm", "key", "shown"),
    [
        ("100", None, ("100 BPM", "")),
        (None, "D Dorian", ("", "D Dorian")),
        ("120.50", "F#m", ("120.50 BPM", "F-sharp minor")),
        ("0", None, ("", "")),
        (None, "Bb", ("", "B-flat major")),
        (None, "G", ("", "G major")),
        (None, None, ("", "")),
    ],
)
def test_tempo_and_key_as_shown(
    tmp_path: Path, bpm: str | None, key: str | None, shown: tuple[str, str]
) -> None:
    path = write_audio(tmp_path / "001.mp3", bpm=bpm, key=key)
    tags = AudioTags.of(path)
    assert (tags.tempo, tags.key) == shown


def test_a_file_without_tags_is_no_fault(tmp_path: Path) -> None:
    path = tmp_path / "001.mp3"
    path.write_bytes(b"\xff\xfb" + bytes(400))
    assert AudioTags.of(path) == AudioTags()


def test_the_picture_is_taken_as_the_tag_gives_it(tmp_path: Path) -> None:
    path = write_audio(tmp_path / "001.mp3", pictures=(b"GIF89a",), picture_type=0)
    assert AudioTags.of(path).cover == Picture(b"GIF89a", "image/jpeg")


def _with_pictures(path: Path, *pictures: tuple[int, str, bytes]) -> Path:
    """Write an mp3 with a picture per ``(type, mime, data)``, in that order."""
    write_audio(path)
    tags = ID3()
    for n, (kind, mime, data) in enumerate(pictures):
        tags.add(APIC(encoding=3, mime=mime, type=kind, desc=str(n), data=data))
    tags.save(path)
    return path


def test_the_front_cover_is_preferred_to_other_pictures(tmp_path: Path) -> None:
    path = _with_pictures(
        tmp_path / "001.mp3", (8, "image/png", b"artist"), (3, "image/jpeg", JPEG)
    )
    assert AudioTags.of(path).cover == Picture(JPEG, "image/jpeg")


def test_a_link_is_no_picture(tmp_path: Path) -> None:
    link = (3, "-->", b"https://example.com/cover.jpg")
    path = _with_pictures(tmp_path / "001.mp3", link)
    assert AudioTags.of(path).cover is None
    path = _with_pictures(tmp_path / "002.mp3", link, (0, "image/jpeg", JPEG))
    assert AudioTags.of(path).cover == Picture(JPEG, "image/jpeg")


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
