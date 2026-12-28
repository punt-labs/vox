"""Tests for :class:`MusicalKey` -- keys in prompts, in ``TKEY`` frames, in words."""

from __future__ import annotations

import pytest

from punt_vox.daemon.programs.musical_key import MusicalKey


@pytest.mark.parametrize(
    ("text", "id3", "words"),
    [
        ("dreamwave at 100 BPM in C major, lush pads", "C", "C major"),
        ("outrun driver at 118 BPM in A minor, saw lead", "Am", "A minor"),
        ("retrowave at 115 BPM in F-sharp minor", "F#m", "F-sharp minor"),
        ("progressive trance at 132 BPM in F# minor", "F#m", "F-sharp minor"),
        ("medium swing at 132 BPM in B-flat, muted trumpet", "Bb", "B-flat major"),
        ("slow ballad in E♭ major", "Eb", "E-flat major"),
        ("Rhodes intro; 78 BPM, D minor, gentle", "Dm", "D minor"),
        ("warm cassette hiss over a C minor pad", "Cm", "C minor"),
        ("swing waltz at 150 BPM in F 3/4, trumpet", "F", "F major"),
        ("modal jazz at 112 BPM in D dorian", "D Dorian", "D Dorian"),
        ("dread in C phrygian dominant", "C Phrygian dominant", "C Phrygian dominant"),
        ("boss theme in D harmonic minor", "D harmonic minor", "D harmonic minor"),
        ("nocturne in A minor turning to A major", "Am", "A minor"),
    ],
)
def test_a_key_in_a_prompt(text: str, id3: str, words: str) -> None:
    key = MusicalKey.in_text(text)
    assert key is not None
    assert (key.id3, key.words) == (id3, words)


@pytest.mark.parametrize(
    "text",
    [
        "soleá at 56 BPM in Phrygian, slow falsetas",
        "a minor change of mood",
        "A minor-key dirge",
        "bright major-key etude",
        "guitar in D&B style",
        "in A-list company",
        "typing with a soft page turn",
        "",
    ],
)
def test_no_key_is_guessed(text: str) -> None:
    assert MusicalKey.in_text(text) is None


@pytest.mark.parametrize(
    ("value", "words"),
    [
        ("C", "C major"),
        ("Am", "A minor"),
        ("F#m", "F-sharp minor"),
        ("Bb", "B-flat major"),
    ],
)
def test_the_id3_form_reads_back_in_words(value: str, words: str) -> None:
    key = MusicalKey.from_id3(value)
    assert key is not None
    assert (key.words, key.id3) == (words, value)


@pytest.mark.parametrize("value", ["D Dorian", "8A", "o", "", "H", "Cmaj"])
def test_other_values_are_not_the_id3_form(value: str) -> None:
    assert MusicalKey.from_id3(value) is None
