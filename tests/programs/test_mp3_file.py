"""Tests for what is read from real mp3 files, and what is written to them."""

from __future__ import annotations

import errno
import logging
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from _audio_files import JPEG, write_audio
from mutagen import MutagenError
from mutagen.id3 import APIC, ID3, TXXX

from punt_vox.core.types.programs.track_origin import BasedOn, TrackOrigin
from punt_vox.daemon.programs.audio_tags import AudioTags, Picture
from punt_vox.daemon.programs.mp3_file import (
    AUDIO_FAULTS,
    read_length,
    read_tags,
    readable_tags,
    recorded_length,
    write_tags,
)
from punt_vox.daemon.programs.part_tags import PartTags

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def test_name_tempo_key_and_cover(tmp_path: Path) -> None:
    path = write_audio(
        tmp_path / "002.mp3", title="Dreamwave", bpm="100", key="C", pictures=(JPEG,)
    )
    assert read_tags(path) == AudioTags(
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
    tags = read_tags(path)
    assert (tags.tempo, tags.key) == shown


def test_a_file_without_tags_is_no_fault(tmp_path: Path) -> None:
    path = tmp_path / "001.mp3"
    path.write_bytes(b"\xff\xfb" + bytes(400))
    assert read_tags(path) == AudioTags()


def test_the_picture_is_taken_as_the_tag_gives_it(tmp_path: Path) -> None:
    path = write_audio(tmp_path / "001.mp3", pictures=(b"GIF89a",), picture_type=0)
    assert read_tags(path).cover == Picture(b"GIF89a", "image/jpeg")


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
    assert read_tags(path).cover == Picture(JPEG, "image/jpeg")


def test_a_link_is_no_picture(tmp_path: Path) -> None:
    link = (3, "-->", b"https://example.com/cover.jpg")
    path = _with_pictures(tmp_path / "001.mp3", link)
    assert read_tags(path).cover is None
    path = _with_pictures(tmp_path / "002.mp3", link, (0, "image/jpeg", JPEG))
    assert read_tags(path).cover == Picture(JPEG, "image/jpeg")


def test_the_length_is_read_from_the_audio(tmp_path: Path) -> None:
    path = write_audio(tmp_path / "001.mp3", ms=3_000, title="Reel", pictures=(JPEG,))
    assert read_length(path) == pytest.approx(3_000, abs=60)


def test_a_file_that_is_no_audio_has_no_length(tmp_path: Path) -> None:
    path = tmp_path / "001.mp3"
    path.write_bytes(b"audio")
    with pytest.raises(MutagenError):
        read_length(path)


@pytest.mark.parametrize("cut", [11, 40, 200, 2_000])
def test_a_damaged_file_raises_only_the_named_faults(tmp_path: Path, cut: int) -> None:
    path = write_audio(tmp_path / "001.mp3", title="Reel", pictures=(JPEG * 20,))
    whole = path.read_bytes()
    path.write_bytes(whole[:cut])
    try:
        read_tags(path)
        read_length(path)
    except AUDIO_FAULTS:
        return


_TAGS = PartTags(
    "Dreamwave", "Night Drive", "synthwave", 2, 12, 100, "Am", prompt="warm pads / 夜"
)


def test_written_tags_are_read_back_and_the_audio_is_kept(tmp_path: Path) -> None:
    path = write_audio(tmp_path / "002.mp3", ms=1_000)
    length = read_length(path)
    write_tags(_TAGS, path)
    assert read_tags(path) == AudioTags(
        title="Dreamwave",
        tempo="100 BPM",
        key="A minor",
        album="Night Drive",
        genre="synthwave",
        track=2,
        prompt="warm pads / 夜",
    )
    assert read_length(path) == length


_ORIGIN = TrackOrigin(
    base_prompt="warm pads,\nslow / 夜 " + "x" * 3_980,
    style="synthwave",
    mood="calm",
    model="music_v1",
    date="2026-12-31T16:54:00Z",
    user_request="like Dawn Patrol,\nbut slower 🌙",
    based_on=BasedOn("1a2b3c", "Dawn Patrol", 3, "First Light"),
)


@pytest.mark.parametrize(
    "origin", [_ORIGIN, TrackOrigin(), TrackOrigin(based_on=BasedOn("1a2b3c", "Dawn"))]
)
def test_the_record_written_is_the_record_read(
    tmp_path: Path, origin: TrackOrigin
) -> None:
    path = write_audio(tmp_path / "002.mp3")
    write_tags(replace(_TAGS, origin=origin), path)
    assert read_tags(path).origin == origin


def _custom_frames(path: Path) -> dict[str, str]:
    frames = ID3(path).getall("TXXX")
    return {str(f.desc): str(f) for f in frames if isinstance(f, TXXX)}


def test_each_fact_of_the_record_has_a_frame_and_an_unknown_one_has_none(
    tmp_path: Path,
) -> None:
    path = write_audio(tmp_path / "002.mp3")
    write_tags(replace(_TAGS, origin=_ORIGIN), path)
    frames = _custom_frames(path)
    assert frames == {
        "vox prompt": "warm pads / 夜",
        "vox base prompt": _ORIGIN.base_prompt,
        "vox style": "synthwave",
        "vox mood": "calm",
        "vox model": "music_v1",
        "vox date": "2026-12-31T16:54:00Z",
        "vox request": "like Dawn Patrol,\nbut slower 🌙",
        "vox based on id": "1a2b3c",
        "vox based on album": "Dawn Patrol",
        "vox based on track": "3",
        "vox based on title": "First Light",
    }
    write_tags(_TAGS, path)
    assert list(_custom_frames(path)) == ["vox prompt"]


def test_tagging_a_file_that_is_no_mp3_keeps_its_bytes(tmp_path: Path) -> None:
    path = tmp_path / "002.mp3"
    path.write_bytes(b"not an mp3")
    write_tags(_TAGS, path)
    assert read_tags(path).title == "Dreamwave"
    assert path.read_bytes().endswith(b"not an mp3")


def test_tagging_in_a_missing_folder_names_the_disk_fault(tmp_path: Path) -> None:
    path = tmp_path / "gone" / "002.mp3"
    with pytest.raises(FileNotFoundError) as caught:
        write_tags(_TAGS, path)
    assert caught.value.errno == errno.ENOENT


@pytest.mark.parametrize("read", [read_tags, read_length])
def test_a_missing_file_raises_a_named_fault(
    tmp_path: Path, read: Callable[[Path], object]
) -> None:
    with pytest.raises(AUDIO_FAULTS, match="No such file"):
        read(tmp_path / "gone.mp3")


def test_a_missing_file_has_no_tags_and_the_log_says_why(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        assert readable_tags(tmp_path / "gone.mp3") == AudioTags()
    assert "no tags read from" in caplog.text
    assert "No such file" in caplog.text


@pytest.mark.parametrize("content", [None, b"not an mp3"])
def test_a_length_that_cannot_be_read_is_not_recorded_and_the_log_says_why(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: bytes | None
) -> None:
    path = tmp_path / "001.mp3"
    if content is not None:
        path.write_bytes(content)
    with caplog.at_level(logging.WARNING):
        assert recorded_length(path) is None
    assert "no length recorded for 001.mp3" in caplog.text
