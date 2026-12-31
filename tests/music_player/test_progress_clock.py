"""Tests for ``ProgressClock``: one tick at each whole second a track reaches."""

from __future__ import annotations

import asyncio
import time

import pytest

from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.daemon.music_player.progress_bar import ProgressClock


@pytest.mark.parametrize(
    ("elapsed_ms", "now", "wait"), [(4_900, 0, 0.11), (4_900, 0.5, 0.61), (0, 0, 1.01)]
)
def test_the_next_tick_is_just_after_the_next_whole_second(
    elapsed_ms: int, now: float, wait: float
) -> None:
    position = PlaybackPosition(elapsed_ms, 60_000, advancing=True, measured_at=0)
    assert ProgressClock.wait_until_next(position, now) == pytest.approx(wait)


@pytest.mark.parametrize(("speed", "wait"), [(1.0, 0.61), (1.25, 0.49), (1.5, 0.41)])
def test_a_faster_track_reaches_its_next_second_sooner(
    speed: float, wait: float
) -> None:
    position = PlaybackPosition(4_400, 60_000, True, 0, speed)
    assert ProgressClock.wait_until_next(position, 0) == pytest.approx(wait)


@pytest.mark.parametrize(
    "position",
    [
        PlaybackPosition(900, 60_000, advancing=False, measured_at=0),
        PlaybackPosition(60_000, 60_000, advancing=True, measured_at=0),
        PlaybackPosition(0, 0, advancing=True, measured_at=0),
    ],
    ids=["paused", "at the end", "no length at all"],
)
def test_a_time_that_stands_still_has_no_next_tick(position: PlaybackPosition) -> None:
    assert ProgressClock.wait_until_next(position, 0) is None


def _nearly_a_second() -> PlaybackPosition:
    return PlaybackPosition(990, None, advancing=True, measured_at=time.monotonic())


async def test_it_goes_on_ticking_when_nobody_answers_a_tick() -> None:
    twice = asyncio.Event()
    ticks: list[int] = []

    def _tick() -> None:
        ticks.append(1)
        if len(ticks) == 2:
            twice.set()

    clock = ProgressClock(_tick)
    clock.follow(_nearly_a_second())
    await asyncio.wait_for(twice.wait(), 30)
    clock.follow(None)


async def test_following_nothing_drops_the_tick_that_waited() -> None:
    ticks: list[int] = []
    clock = ProgressClock(lambda: ticks.append(1))
    clock.follow(_nearly_a_second())
    clock.follow(None)
    await asyncio.sleep(0.2)
    assert ticks == []
