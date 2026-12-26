"""Tests for :class:`CaptureLevel`: the level of a capture's first second."""

from __future__ import annotations

import logging
from array import array
from typing import TYPE_CHECKING

from punt_vox.daemon.conversation_mode.audio_chunk import AudioChunk
from punt_vox.daemon.voice_call.capture_probe import CaptureLevel

if TYPE_CHECKING:
    import pytest

_LOGGER = "punt_vox.daemon.voice_call.capture_probe"


def _chunk(samples: array[int], duration_s: float) -> AudioChunk:
    return AudioChunk(samples.tobytes(), duration_s)


def _lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.message for r in caplog.records if r.name == _LOGGER]


def test_the_level_is_logged_when_the_first_second_completes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    meter = CaptureLevel("aec")
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        meter.measure(_chunk(array("h", [16384] * 8000), 0.5))
        assert _lines(caplog) == []
        meter.measure(_chunk(array("h", [0] * 8000), 0.5))
    assert _lines(caplog) == [
        "Call capture level over the first second: peak 16384, rms 11585"
    ]


def test_blocks_after_the_first_second_are_ignored(
    caplog: pytest.LogCaptureFixture,
) -> None:
    meter = CaptureLevel("aec")
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        meter.measure(_chunk(array("h", [1] * 16000), 1.0))
        meter.measure(_chunk(array("h", [32767] * 16000), 1.0))
    assert _lines(caplog) == ["Call capture level over the first second: peak 1, rms 1"]


def test_an_empty_first_second_logs_zeros(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        CaptureLevel("aec").measure(_chunk(array("h"), 1.0))
    assert _lines(caplog) == ["Call capture level over the first second: peak 0, rms 0"]


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.message for r in caplog.records if r.levelno == logging.WARNING]


def test_a_loud_first_second_contradicts_a_declared_headset(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        CaptureLevel("headset").measure(_chunk(array("h", [8000] * 16000), 1.0))
    (warning,) = _warnings(caplog)
    assert warning == (
        "Call declared a headset, but the first second of capture is loud "
        "(peak 8000, rms 8000): the speaker may be feeding the microphone"
    )


def test_the_contradiction_is_logged_once_the_second_is_in_not_before(
    caplog: pytest.LogCaptureFixture,
) -> None:
    meter = CaptureLevel("headset")
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        meter.measure(_chunk(array("h", [8000] * 8000), 0.5))
        assert _warnings(caplog) == []
        meter.measure(_chunk(array("h", [8000] * 8000), 0.5))
    assert len(_warnings(caplog)) == 1


def test_a_quiet_first_second_agrees_with_a_declared_headset(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        CaptureLevel("headset").measure(_chunk(array("h", [300] * 16000), 1.0))
    assert _warnings(caplog) == []


def test_a_loud_first_second_contradicts_nothing_else(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        CaptureLevel("aec").measure(_chunk(array("h", [8000] * 16000), 1.0))
    assert _warnings(caplog) == []
