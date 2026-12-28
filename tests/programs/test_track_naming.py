"""Tests for the name, tempo and key a prompt gives a new track.

The prompts are real ones, from the albums vox has made.
"""

from __future__ import annotations

import pytest

from punt_vox.daemon.programs.track_naming import DistinctNames, TrackPrompt


@pytest.mark.parametrize(
    ("prompt", "name"),
    [
        ("dreamwave at 100 BPM in C major, lush pad chords", "Dreamwave"),
        (
            "boy-group EDM banger at 130 BPM in E minor: trap verse",
            "Boy-group EDM Banger",
        ),
        ("slow drone in C major, warm analog pads", "Slow Drone"),
        ("Chopin-style nocturne in E-flat major, 60 BPM", "Chopin-style Nocturne"),
        ("112 BPM in F-sharp minor, marimba pluck lead, airy", "Marimba Pluck Lead"),
        (
            "future-bass anthem at 150 BPM half-time in D-flat major",
            "Future-bass Anthem",
        ),
        ("sunlit F lydian pads, high harmonics", "Sunlit Pads"),
        ("lilting waltz in 5/4 at 112 BPM in D major", "Lilting Waltz in 5/4"),
        ("battle ambience before the fight, drums", "Battle Ambience Before the Fight"),
        (
            "Brisk confident typing in short concentrated bursts, a chair creak",
            "Brisk Confident Typing",
        ),
        ("deep house at a slow 60 to 70 BPM groove", "Deep House"),
        ("taranta, free rubato in F-sharp Phrygian", "Taranta"),
        ("bell\x00tones\nrising", "Bell Tones Rising"),
    ],
)
def test_the_opening_words_are_the_name(prompt: str, name: str) -> None:
    assert TrackPrompt(prompt).name == name


def test_a_long_word_is_cut_to_the_limit() -> None:
    assert TrackPrompt("x" * 500).name == "X" + "x" * 31


def test_the_base_names_a_track_whose_own_words_do_not() -> None:
    assert TrackPrompt("112 BPM, C major", "warm pads, wide").name == "Warm Pads"


@pytest.mark.parametrize("prompt", ["", "120 BPM in C major", "...", " , ; "])
def test_a_prompt_without_words_gives_no_name(prompt: str) -> None:
    assert TrackPrompt(prompt).name == ""


@pytest.mark.parametrize(
    ("prompt", "bpm"),
    [
        ("dreamwave at 100 BPM in C major", 100),
        ("idol anthem at 150 BPM half-time", 150),
        ("Rhodes intro; 78bpm, D minor", 78),
        ("a groove at 90-100 BPM", None),
        ("a groove at 90 to 100 BPM", None),
        ("a groove at 92.5 BPM", None),
        ("a groove at 9000 BPM", None),
        ("12-bar blues in A", None),
    ],
)
def test_the_tempo_is_read_never_guessed(prompt: str, bpm: int | None) -> None:
    assert TrackPrompt(prompt).bpm == bpm


def test_the_base_gives_the_tempo_and_key_the_track_leaves_open() -> None:
    prompt = TrackPrompt("soft bells in A minor", "synthwave at 100 BPM in C major")
    assert (prompt.bpm, prompt.key and prompt.key.words) == (100, "A minor")


class TestDistinctNames:
    def test_a_later_track_of_the_same_name_is_numbered(self) -> None:
        names = DistinctNames(())
        assert [names.claim("Soleá") for _ in range(3)] == [
            "Soleá",
            "Soleá 2",
            "Soleá 3",
        ]

    def test_a_name_the_album_already_has_is_taken(self) -> None:
        assert DistinctNames(["dreamwave"]).claim("Dreamwave") == "Dreamwave 2"

    def test_a_number_already_in_use_is_skipped(self) -> None:
        names = DistinctNames(["Reel", "Reel 2"])
        assert names.claim("Reel") == "Reel 3"

    def test_a_numbered_name_stays_within_the_limit(self) -> None:
        name = "x" * 32
        assert len(DistinctNames([name]).claim(name)) == 32
