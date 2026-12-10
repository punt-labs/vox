"""A single-thread worker for blocking reads that may never return."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["ReadWorker"]


@final
class ReadWorker:
    """Run blocking reads on one thread this object owns.

    A read that hangs strands that one thread and nothing else. The loop's
    shared executor (``asyncio.to_thread``) would lose a slot per hung read
    until nothing else could run. A caller that stops waiting calls
    :meth:`abandon`; until the thread returns, :meth:`is_stuck` says so, so the
    caller can skip scheduling a read that would only queue behind it.
    """

    __slots__ = ("_abandoned", "_executor", "_reading")

    _executor: ThreadPoolExecutor
    # Set by the worker thread while it is inside a read.
    _reading: threading.Event
    # True once a caller gave up waiting. Touched on the event loop only.
    _abandoned: bool

    def __new__(cls, name: str) -> Self:
        """Create a worker whose thread is named after *name*."""
        self = super().__new__(cls)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self._reading = threading.Event()
        self._abandoned = False
        return self

    async def run(self, read: Callable[[], None]) -> None:
        """Run *read* on the worker thread and wait for it."""
        await asyncio.get_running_loop().run_in_executor(
            self._executor, self._mark_busy, read
        )

    def abandon(self) -> None:
        """Record that the caller stopped waiting for the read in flight."""
        self._abandoned = True

    def is_stuck(self) -> bool:
        """Return whether an abandoned read is still running on the thread."""
        if self._abandoned and not self._reading.is_set():
            self._abandoned = False  # it returned; the thread is free again
        return self._abandoned

    def _mark_busy(self, read: Callable[[], None]) -> None:
        self._reading.set()
        try:
            read()
        finally:
            self._reading.clear()
