"""Tests for :mod:`punt_vox.core.types.track_request`."""

from __future__ import annotations

from punt_vox.core.types.track_request import TrackRequest


def test_it_carries_the_prompt_and_the_length() -> None:
    request = TrackRequest("calm piano", 120_000)
    assert (request.prompt, request.duration_ms) == ("calm piano", 120_000)


def test_two_equal_requests_are_equal() -> None:
    assert TrackRequest("a", 1) == TrackRequest("a", 1)
    assert TrackRequest("a", 1) != TrackRequest("a", 2)
