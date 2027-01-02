"""Run code beside a test, and wait for what it does, however slow the machine is."""

from __future__ import annotations

import asyncio
import inspect
import time
import traceback
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar, copy_context
from types import FunctionType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Coroutine

__all__ = ["running", "until"]

_CANCEL_AGAIN_S = 1.0
# The code that ``running`` runs; every task it starts inherits this.
_WORK: ContextVar[object] = ContextVar("_WORK")
# Kept, because asyncio logs the end of a pending task in whichever test runs by then.
_ABANDONED: list[asyncio.Task[object]] = []


async def until(done: Callable[[], bool], within_s: float = 30.0) -> None:
    """Return once ``done()`` holds; fail the test after ``within_s`` seconds."""
    limit = asyncio.timeout(within_s)
    try:
        async with limit:
            while not done():
                await asyncio.sleep(0.005)
    except TimeoutError:
        if not limit.expired():  # it came from inside the wait
            raise
        # The source of a lambda is the condition; the repr of a method names it.
        is_written_here = isinstance(done, FunctionType)
        what = inspect.getsource(done).strip() if is_written_here else repr(done)
        msg = f"waited {within_s:g} seconds in vain for {what}"
        raise AssertionError(msg) from None


@asynccontextmanager
async def running(
    work: Coroutine[object, object, None], stops_within_s: float = 30.0
) -> AsyncGenerator[None]:
    """Run ``work``, which has no end of its own, for as long as the block lasts.

    When it ended before the block did, raise what ended it. The block itself then
    fails too, but only with a wait that was in vain. Otherwise the error of the block
    comes out, with a note of what went wrong while ``work`` was stopped. ``work`` has
    ``stops_within_s`` seconds to stop, and not stopping fails the test.

    Only a block that failed cancels again, to end with its error. After one that
    succeeded ``work`` gets the one cancel that voxd and the panel give it.
    """
    context = copy_context()
    context.run(_WORK.set, work)
    task = asyncio.create_task(work, context=context)
    try:
        yield
    except BaseException as failed:
        had_ended = task.done()
        try:
            await _stop(task, work, stops_within_s, again_s=_CANCEL_AGAIN_S)
        except Exception as fault:
            if had_ended:
                raise
            told = "".join(traceback.format_exception(fault, chain=False))
            failed.add_note(f"While the code under test was stopped:\n{told}")
        raise
    await _stop(task, work, stops_within_s, again_s=stops_within_s)


async def _stop(
    task: asyncio.Task[None], work: object, within_s: float, again_s: float
) -> None:
    """Cancel ``task``, again every ``again_s`` seconds, and raise a fault that ends it.

    Lux's listener loses a cancel that comes while its connection closes. A task group
    that is stopping does not pass on another, so each task of ``work`` gets its own.
    """
    was_running = task.cancel()
    deadline = time.monotonic() + within_s
    while not task.done():
        await asyncio.wait([task], timeout=min(again_s, within_s))
        left = [
            one for one in asyncio.all_tasks() if one.get_context().get(_WORK) is work
        ]
        if not task.done() and time.monotonic() >= deadline:
            for one in left:
                # The loop would wait for it on closing, and nobody would see this.
                asyncio._unregister_task(one)
            _ABANDONED.extend(left)
            msg = f"the code under test still ran {within_s:g} seconds after the test"
            raise AssertionError(f"{msg}: {left}")
        for one in left:
            one.cancel()
    with suppress(asyncio.CancelledError):
        await task
    assert was_running, "the code under test ended before the test did"
