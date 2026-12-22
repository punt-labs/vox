"""Tests for :mod:`punt_vox.daemon.conversation_mode.input_request`."""

from __future__ import annotations

from punt_vox.daemon.conversation_mode.input_request import InputRequest


def _ignore(*_args: object) -> None:
    pass


def test_it_carries_the_rate_the_block_size_and_the_callback() -> None:
    request = InputRequest(16_000.0, 320, _ignore)
    assert (request.samplerate, request.blocksize) == (16_000.0, 320)
    assert request.callback is _ignore


def test_it_is_a_value_two_equal_requests_are_equal() -> None:
    assert InputRequest(16_000.0, 0, _ignore) == InputRequest(16_000.0, 0, _ignore)
    assert InputRequest(16_000.0, 0, _ignore) != InputRequest(22_050.0, 0, _ignore)
