"""Tests for :func:`is_slip`."""

from __future__ import annotations

import pytest

from punt_vox.daemon.voice_call.spoken_words import is_slip


@pytest.mark.parametrize(
    ("said", "heard"),
    [
        ("same", "same"),
        ("start", "starts"),
        ("would", "could"),
        ("the", "a"),
        ("monday", "monday"),
    ],
)
def test_a_recognizer_slip_is_noise(said: str, heard: str) -> None:
    assert is_slip(said, heard)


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
        ("monday", "friday"),
        ("monday", "mundane"),
        ("october", "november"),
        ("version", "version2"),
        ("fifteen", "fifty"),
    ],
)
def test_a_changed_content_word_is_not_noise(said: str, heard: str) -> None:
    assert not is_slip(said, heard)
