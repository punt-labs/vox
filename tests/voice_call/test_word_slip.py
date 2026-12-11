"""Tests for :mod:`punt_vox.voxd.voice_call.word_slip`."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.word_slip import WordSlip


@pytest.mark.parametrize(
    ("said", "heard"),
    [("same", "same"), ("start", "starts"), ("would", "could"), ("the", "a")],
)
def test_a_recognizer_slip_is_noise(said: str, heard: str) -> None:
    assert WordSlip.is_noise(said, heard)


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
    assert not WordSlip.is_noise(said, heard)
