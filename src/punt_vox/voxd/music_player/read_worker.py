"""A single-thread worker for blocking reads that may never return."""

from __future__ import annotations

import asyncio
import time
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
    until nothing else could run. :meth:`busy_since` says when the read in
    flight began, so a caller can tell a stuck read from a slow one and skip
    scheduling work that would only queue behind it. When a read returns,
    *on_idle* is called on the event loop that submitted it.
    """

    __slots__ = ("_busy_since", "_executor", "_loop", "_on_idle")

    _executor: ThreadPoolExecutor
    # Monotonic start of the read in flight. ``None`` between reads: absence is
    # the state "idle". Written by the worker thread, read on the event loop.
    _busy_since: float | None
    # The loop the last read was submitted from; ``None`` until the first.
    _loop: asyncio.AbstractEventLoop | None
    _on_idle: Callable[[], None]

    def __new__(cls, name: str, on_idle: Callable[[], None]) -> Self:
        """Create a worker whose thread is named after *name*."""
        self = super().__new__(cls)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self._busy_since = None
        self._loop = None
        self._on_idle = on_idle
        return self

    @property
    def busy_since(self) -> float | None:
        """Return the monotonic time the read in flight began, or ``None`` if idle."""
        return self._busy_since

    def stuck_since(self, after: float) -> float | None:
        """Return when the read in flight began if it has run *after* seconds.

        ``None`` means no read has run that long (idle, or just started): the
        healthy state, not a missing value.
        """
        began = self._busy_since
        if began is None or time.monotonic() - began < after:
            return None
        return began

    async def run(self, read: Callable[[], None]) -> None:
        """Run *read* on the worker thread and wait for it."""
        self._loop = asyncio.get_running_loop()
        await self._loop.run_in_executor(self._executor, self._mark_busy, read)

    def shutdown(self) -> None:
        """Stop accepting reads and drop any still queued.

        A read already running cannot be interrupted; its thread ends when the
        read returns, and nothing waits for it.
        """
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _mark_busy(self, read: Callable[[], None]) -> None:
        self._busy_since = time.monotonic()
        try:
            read()
        finally:
            self._busy_since = None
            self._announce_idle()

    def _announce_idle(self) -> None:
        """Tell the submitting loop the thread is free, from the worker thread."""
        if self._loop is None:
            return
        try:
            self._loop.call_soon_threadsafe(self._on_idle)
        except RuntimeError:
            return  # the loop closed: the daemon is stopping, nobody to tell
