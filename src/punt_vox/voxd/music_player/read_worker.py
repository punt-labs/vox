"""A single daemon thread for blocking reads that may never return."""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["ReadWorker"]

logger = logging.getLogger(__name__)


@final
class _Job:
    """One read, and the future on its loop that the caller awaits."""

    __slots__ = ("_done", "_loop", "_read")

    _read: Callable[[], None]
    _loop: asyncio.AbstractEventLoop
    _done: asyncio.Future[None]

    def __new__(cls, read: Callable[[], None], loop: asyncio.AbstractEventLoop) -> Self:
        """Create a job whose result is awaited on *loop*."""
        self = super().__new__(cls)
        self._read = read
        self._loop = loop
        self._done = loop.create_future()
        return self

    @property
    def done(self) -> asyncio.Future[None]:
        """Return the future that completes when the read has run."""
        return self._done

    def execute(self) -> BaseException | None:
        """Run the read on the calling thread; return what it raised, if anything."""
        try:
            self._read()
        except Exception as exc:
            # Handed to the awaiting caller, which decides what a fault means.
            logger.debug("music: a worker read raised", exc_info=True)
            return exc
        return None

    def resolve(self, error: BaseException | None) -> None:
        """Complete the future from any thread; a closed loop is not an error."""
        try:
            self._loop.call_soon_threadsafe(self._settle, error)
        except RuntimeError:
            return  # the loop closed: the daemon is stopping, nobody is waiting

    def call_on_loop(self, callback: Callable[[], None]) -> None:
        """Call *callback* on the job's loop from any thread, if it is still open."""
        try:
            self._loop.call_soon_threadsafe(callback)
        except RuntimeError:
            return  # the loop closed: the daemon is stopping, nobody to tell

    def _settle(self, error: BaseException | None) -> None:
        if self._done.done():
            return  # the caller stopped waiting (timeout or cancel)
        if error is None:
            self._done.set_result(None)
        else:
            self._done.set_exception(error)


@final
class ReadWorker:
    """Run blocking reads on one daemon thread this object owns.

    A read that hangs strands that one thread and nothing else. The loop's
    shared executor (``asyncio.to_thread``) would lose a slot per hung read
    until nothing else could run. The thread is a daemon on purpose: an
    executor's threads are joined at interpreter exit, so one hung manifest
    read would keep the daemon process alive after it was told to stop.

    :meth:`busy_since` says when the read in flight began, so a caller can
    tell a stuck read from a slow one and skip scheduling work that would only
    queue behind it. When a read returns, *on_idle* is called on the event loop
    that submitted it. After :meth:`shutdown` the worker answers every call
    quietly and does nothing.
    """

    __slots__ = ("_busy_since", "_closed", "_jobs", "_name", "_on_idle", "_thread")

    _name: str
    _jobs: queue.SimpleQueue[_Job | None]
    # Monotonic start of the read in flight. ``None`` between reads: absence is
    # the state "idle". Written by the worker thread, read on the event loop.
    _busy_since: float | None
    _closed: bool
    _on_idle: Callable[[], None]
    # Started on the first read; ``None`` until then.
    _thread: threading.Thread | None

    def __new__(cls, name: str, on_idle: Callable[[], None]) -> Self:
        """Create a worker whose thread is named after *name*."""
        self = super().__new__(cls)
        self._name = name
        self._jobs = queue.SimpleQueue()
        self._busy_since = None
        self._closed = False
        self._on_idle = on_idle
        self._thread = None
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
        """Run *read* on the worker thread and wait for it.

        Returns without running it once the worker is shut down: a late caller
        has nothing to act on, and raising would only surface noise at stop.
        """
        if self._closed:
            return
        job = _Job(read, asyncio.get_running_loop())
        self._start_once()
        self._jobs.put(job)
        await job.done

    def shutdown(self) -> None:
        """Stop the worker; queued reads are released unrun.

        A read already running cannot be interrupted; its thread is a daemon,
        so nothing waits for it.
        """
        self._closed = True
        self._jobs.put(None)

    def _start_once(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._serve, name=self._name, daemon=True
            )
            self._thread.start()

    def _serve(self) -> None:
        """Take jobs until shutdown; run in the worker thread."""
        while (job := self._jobs.get()) is not None:
            if self._closed:
                job.resolve(None)
                continue
            self._busy_since = time.monotonic()
            error = job.execute()
            self._busy_since = None
            self._announce_idle(job)
            job.resolve(error)

    def _announce_idle(self, job: _Job) -> None:
        """Tell the submitting loop the thread is free, unless shut down."""
        if not self._closed:
            job.call_on_loop(self._on_idle)
