"""Tests for ``RetryTimer``: later each time, once at a time, and at once on demand."""

from __future__ import annotations

import pytest
from punt_lux.client.window_launch import WindowLaunch

from punt_vox.core.lux_common.retry_timer import RetryTimer
from test_lux_common.manual_clock import ManualClock


@pytest.fixture
async def clock(monkeypatch: pytest.MonkeyPatch) -> ManualClock:
    """Return the clock the timer of the test waits on."""
    return ManualClock(monkeypatch)


async def test_a_failure_calls_the_action_after_the_delay(clock: ManualClock) -> None:
    calls: list[int] = []
    timer = RetryTimer(lambda: calls.append(1), 1.0)
    timer.failed()
    await clock.advance(0.9)
    assert (calls, timer.is_failing) == ([], True)
    await clock.advance(0.1)
    assert calls == [1]


async def test_failures_before_the_action_runs_count_once(clock: ManualClock) -> None:
    calls: list[int] = []
    timer = RetryTimer(lambda: calls.append(1), 1.0)
    for _ in range(5):
        timer.failed()
    await clock.advance(60)
    assert calls == [1]


async def test_each_failure_in_a_row_waits_longer_up_to_the_cap(
    clock: ManualClock,
) -> None:
    timer = RetryTimer(lambda: timer.failed(), 1.0)
    timer.failed()
    await clock.advance(120)
    assert clock.delays[:8] == [1, 2, 4, 8, 16, 30, 30, 30]


async def test_success_ends_the_retries(clock: ManualClock) -> None:
    calls: list[int] = []
    timer = RetryTimer(lambda: calls.append(1), 1.0)
    timer.failed()
    timer.succeeded()
    await clock.advance(60)
    assert (calls, timer.is_failing) == ([], False)


async def test_the_first_failure_after_a_success_waits_the_first_delay(
    clock: ManualClock,
) -> None:
    timer = RetryTimer(lambda: timer.failed(), 1.0)
    timer.failed()
    await clock.advance(10)
    timer.succeeded()
    timer.failed()
    assert clock.delays[-1] == 1


async def test_hurry_acts_now_and_only_after_a_failure(clock: ManualClock) -> None:
    calls: list[int] = []
    timer = RetryTimer(lambda: calls.append(1), 30.0)
    timer.hurry()
    assert calls == []
    timer.failed()
    timer.hurry()
    assert (calls, clock.is_idle) == ([1], True)


@pytest.mark.parametrize("hurried", [False, True])
async def test_the_action_does_not_get_the_launch_of_the_click_that_failed(
    clock: ManualClock, *, hurried: bool
) -> None:
    launches: list[WindowLaunch] = []
    timer = RetryTimer(lambda: launches.append(WindowLaunch.current()), 1.0)
    with WindowLaunch("here").serving():
        timer.failed()
        if hurried:
            timer.hurry()
    await clock.advance(1)
    assert [bool(launch) for launch in launches] == [False]
