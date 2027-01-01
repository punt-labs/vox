"""Run code beside a test, and wait for what it does, however slow the machine is."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Coroutine

__all__ = ["running", "until"]


async def until(done: Callable[[], bool], within_s: float = 30.0) -> None:
    """Return once ``done()`` holds; raise ``TimeoutError`` after ``within_s``."""
    async with asyncio.timeout(within_s):
        while not done():
            await asyncio.sleep(0.005)


@asynccontextmanager
async def running(work: Coroutine[object, object, None]) -> AsyncGenerator[None]:
    """Run ``work``, which has no end of its own, for as long as the block lasts.

    When it ended before the block did, raise what ended it. The block itself then
    fails too, but only with a wait that was in vain.
    """
    task = asyncio.create_task(work)
    try:
        yield
    finally:
        was_running = task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        assert was_running, "the code under test ended before the test did"
