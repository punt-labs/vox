"""Tests for ``RetryTimer``: later each time, once at a time, and at once on demand."""

from __future__ import annotations

import asyncio

from punt_vox.daemon.music_player.retry_timer import RetryTimer


async def test_a_failure_calls_the_action_after_the_delay() -> None:
    calls: list[int] = []
    timer = RetryTimer(lambda: calls.append(1), 0.02)
    timer.failed()
    assert (calls, timer.is_failing) == ([], True)
    await asyncio.sleep(0.1)
    assert calls == [1]


async def test_failures_before_the_action_runs_count_once() -> None:
    calls: list[int] = []
    timer = RetryTimer(lambda: calls.append(1), 0.02)
    for _ in range(5):
        timer.failed()
    await asyncio.sleep(0.1)
    assert calls == [1]


async def test_each_failure_in_a_row_waits_longer() -> None:
    calls: list[int] = []

    def _fail_again() -> None:
        calls.append(1)
        timer.failed()

    timer = RetryTimer(_fail_again, 0.02)
    timer.failed()
    await asyncio.sleep(0.5)
    timer.succeeded()
    # 0.02, 0.06, 0.14, 0.30: a fixed delay would give 25 calls.
    assert 2 <= len(calls) <= 5


async def test_success_ends_the_retries() -> None:
    calls: list[int] = []
    timer = RetryTimer(lambda: calls.append(1), 0.02)
    timer.failed()
    timer.succeeded()
    await asyncio.sleep(0.1)
    assert (calls, timer.is_failing) == ([], False)


async def test_hurry_acts_now_and_only_after_a_failure() -> None:
    calls: list[int] = []
    timer = RetryTimer(lambda: calls.append(1), 30.0)
    timer.hurry()
    assert calls == []
    timer.failed()
    timer.hurry()
    assert calls == [1]
