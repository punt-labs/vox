"""Tests for :mod:`punt_vox.daemon.providers.convert`."""

from __future__ import annotations

import pytest

from punt_vox.daemon.providers.convert import rate_to_wpm


@pytest.mark.parametrize(
    ("rate", "wpm"),
    [(100, 175), (90, 157), (200, 350), (50, 87), (33, 57)],
)
def test_rate_scales_the_normal_pace(rate: int, wpm: int) -> None:
    assert rate_to_wpm(rate) == wpm


@pytest.mark.parametrize("rate", [0, -40])
def test_a_rate_that_would_stop_speech_still_speaks(rate: int) -> None:
    assert rate_to_wpm(rate) == 1
