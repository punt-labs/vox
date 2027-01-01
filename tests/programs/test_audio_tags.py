"""Tests for AudioTags: the title a player shows for a track."""

from __future__ import annotations

import pytest

from punt_vox.daemon.programs.audio_tags import AudioTags


@pytest.mark.parametrize(
    ("title", "shown"),
    [
        ("Dreamwave", "Dreamwave"),
        ("", "Track 2"),
        ("002.mp3", "Track 2"),
        ("002", "Track 2"),
    ],
    ids=["real", "empty", "file name", "file name without suffix"],
)
def test_a_title_that_only_repeats_the_file_name_is_replaced(
    title: str, shown: str
) -> None:
    assert AudioTags(title=title).track_title("002.mp3", 2) == shown


@pytest.mark.parametrize(
    ("title", "given"),
    [
        ("Dreamwave", "Dreamwave"),
        ("Track 3", "Track 3"),
        ("Track 2", ""),
        ("", ""),
        ("002.mp3", ""),
        ("002", ""),
    ],
    ids=["real", "another number", "its number", "empty", "file name", "stem"],
)
def test_a_title_that_names_nothing_is_not_a_given_one(title: str, given: str) -> None:
    assert AudioTags(title=title).given_title("002.mp3", 2) == given
