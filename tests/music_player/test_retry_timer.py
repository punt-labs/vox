"""Tests for ``RetryTimer``: later each time, once at a time, and at once on demand."""

from __future__ import annotations

import asyncio
from itertools import pairwise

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
    loop = asyncio.get_running_loop()
    times = [loop.time()]
    enough = asyncio.Event()

    def _fail_again() -> None:
        times.append(loop.time())
        if len(times) == 5:
            enough.set()
        timer.failed()

    timer = RetryTimer(_fail_again, 0.02)
    timer.failed()
    async with asyncio.timeout(10):
        await enough.wait()
    timer.succeeded()
    waits = [later - sooner for sooner, later in pairwise(times)]
    # A busy machine makes a wait longer, never shorter; the loop's clock may round.
    assert [
        w >= d - 0.005 for w, d in zip(waits, (0.02, 0.04, 0.08, 0.16), strict=True)
    ] == [True] * 4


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
