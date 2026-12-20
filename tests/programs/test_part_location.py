"""Tests for :class:`PartLocation` -- a Part's album directory and file name."""

from __future__ import annotations

from pathlib import Path

from punt_vox.daemon.programs.part_location import PartLocation


def test_locations_with_the_same_directory_and_name_are_equal() -> None:
    assert PartLocation(Path("/music/a"), "001.mp3") == PartLocation(
        Path("/music/a"), "001.mp3"
    )


def test_the_same_name_in_another_album_is_another_location() -> None:
    assert PartLocation(Path("/music/a"), "001.mp3") != PartLocation(
        Path("/music/b"), "001.mp3"
    )
