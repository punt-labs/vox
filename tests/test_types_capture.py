"""Tests for punt_vox.core.types.capture -- what one microphone capture measured."""

from __future__ import annotations

import dataclasses

import pytest

from punt_vox.core.types.capture import CaptureWindow


def test_signal_window_delivered_and_has_signal() -> None:
    window = CaptureWindow(sample_rate_hz=16_000, peak=812, samples=16_000, overflows=0)
    assert window.signal
    assert window.delivered


def test_silent_window_has_no_signal() -> None:
    window = CaptureWindow(sample_rate_hz=16_000, peak=0, samples=16_000, overflows=0)
    assert not window.signal
    assert window.delivered


def test_empty_window_delivered_nothing_and_has_no_signal() -> None:
    """Zero samples is the device delivering nothing, not the device hearing silence."""
    window = CaptureWindow(sample_rate_hz=16_000, peak=0, samples=0, overflows=0)
    assert not window.delivered
    assert not window.signal


def test_window_is_frozen_and_slotted() -> None:
    window = CaptureWindow(sample_rate_hz=16_000, peak=1, samples=1, overflows=0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        window.peak = 0  # type: ignore[misc]  # the assignment is the test
    assert not hasattr(window, "__dict__")
