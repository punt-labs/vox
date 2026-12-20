"""Tests for :mod:`punt_vox.daemon.voice_call.word_slip`."""

from __future__ import annotations

import pytest

from punt_vox.daemon.voice_call.word_slip import WordSlip


@pytest.mark.parametrize(
    ("said", "heard"),
    [("same", "same"), ("start", "starts"), ("would", "could"), ("the", "a")],
)
def test_a_recognizer_slip_is_noise(said: str, heard: str) -> None:
    assert WordSlip(said, heard).is_noise()


@pytest.mark.parametrize(
    ("said", "heard"),
    [
        ("start", "begin"),
        ("8080", "8081"),
        ("port8080", "port8081"),
        ("monday", "sunday"),
        ("tuesday", "thursday"),
        ("march", "may"),
        ("three", "free"),
        ("not", "now"),
    ],
)
def test_a_changed_content_word_is_not_noise(said: str, heard: str) -> None:
    assert not WordSlip(said, heard).is_noise()


@pytest.mark.parametrize(
    ("said", "heard", "expected"),
    [
        ("8080", "8081", True),
        ("monday", "friday", True),
        ("monday", "monday", True),
        ("start", "starts", False),
        ("monday", "mundane", False),
    ],
)
def test_is_changed_value_names_digit_and_value_swaps(
    said: str, heard: str, expected: bool
) -> None:
    assert WordSlip(said, heard).is_changed_value() is expected


def test_repr_rebuilds_the_pair() -> None:
    assert repr(WordSlip("a", "b")) == "WordSlip('a', 'b')"
