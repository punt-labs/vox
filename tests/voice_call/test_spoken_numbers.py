"""Tests for :class:`SpokenNumbers`: spoken cardinals as digits."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.spoken_numbers import SpokenNumbers


@pytest.mark.parametrize(
    ("words", "digits", "used"),
    [
        ("zero", "0", 1),
        ("seven", "7", 1),
        ("twelve", "12", 1),
        ("twenty", "20", 1),
        ("twenty one", "21", 2),
        ("twenty twenty", "20", 1),
        ("one hundred", "100", 2),
        ("one hundred twenty one", "121", 4),
        ("one thousand seven hundred seventy nine", "1779", 6),
        ("two thousand", "2000", 2),
        ("twenty one thousand five", "21005", 4),
        ("zero zero seven", "007", 3),
        ("zero seven", "07", 2),
        ("zero zero", "00", 2),
        ("one point five", "1.5", 3),
        ("zero point zero five", "0.05", 4),
        ("fifteen", "15", 1),
        ("one one", "1", 1),
        ("seventeen seventy nine", "17", 1),
        ("seven point", "7", 1),
    ],
)
def test_the_longest_number_the_words_spell_is_read(
    words: str, digits: str, used: int
) -> None:
    assert SpokenNumbers.read(words.split()) == (digits, used)


def test_only_unit_and_ten_words_begin_a_number() -> None:
    assert SpokenNumbers.starts("seven")
    assert SpokenNumbers.starts("forty")
    assert not SpokenNumbers.starts("hundred")
    assert not SpokenNumbers.starts("point")
    assert not SpokenNumbers.starts("table")
