"""A single daemon thread for blocking reads that may never return."""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from collections import deque
from contextlib import suppress
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["ReadWorker"]

logger = logging.getLogger(__name__)


@final
class _Job:
    """One read, and the future on its loop that the caller awaits."""

    __slots__ = ("_done", "_error", "_loop", "_read", "_submitted")

    _read: Callable[[], None]
    _loop: asyncio.AbstractEventLoop
    _done: asyncio.Future[None]
    # What the read raised; ``None`` until it has run, and after a clean run.
    _error: BaseException | None
    # Monotonic time the job was made, before the thread is started or free.
    _submitted: float

    def __new__(cls, read: Callable[[], None], loop: asyncio.AbstractEventLoop) -> Self:
        """Create a job whose result is awaited on *loop*."""
        self = super().__new__(cls)
        self._read = read
        self._loop = loop
        self._done = loop.create_future()
        self._error = None
        self._submitted = time.monotonic()
        return self

    @property
    def done(self) -> asyncio.Future[None]:
        """Return the future that completes when the read has run."""
        return self._done

    @property
    def submitted(self) -> float:
        """Return the monotonic time this read was asked for."""
        return self._submitted

    def execute(self) -> None:
        """Run the read on the calling thread, keeping what it raised."""
        try:
            self._read()
        except Exception as exc:
            # Handed to the awaiting caller, which decides what a fault means.
            logger.debug("music: a worker read raised", exc_info=True)
            self._error = exc

    def resolve(self, on_finished: Callable[[], None]) -> None:
        """Call *on_finished* on the loop, then complete the future there.

        Callable from any thread; a closed loop is not an error.
        """

        def settle() -> None:
            on_finished()
            if self._done.done():
                return  # the caller stopped waiting (timeout or cancel)
            if self._error is None:
                self._done.set_result(None)
            else:
                self._done.set_exception(self._error)

        # A closed loop means the daemon is stopping and nobody is waiting.
        with suppress(RuntimeError):
            self._loop.call_soon_threadsafe(settle)


@final
class ReadWorker:
    """Run blocking reads on one daemon thread this object owns.

    A read that hangs strands that one thread and nothing else. The loop's
    shared executor (``asyncio.to_thread``) would lose a slot per hung read
    until nothing else could run. The thread is a daemon on purpose: an
    executor's threads are joined at interpreter exit, so one hung manifest
    read would keep the daemon process alive after it was told to stop.

    :meth:`stuck_since` says when the oldest unfinished read was asked for, so a
    caller can tell a stuck read from a slow one and skip scheduling work that
    would only queue behind it. It counts from the request, not from the moment
    the thread begins: on a loaded host a caller can give up before then, and
    the read it leaves behind still has the thread's next turn. When a read
    returns, *on_idle* is called on the event loop that submitted it. After
    :meth:`shutdown` the worker answers every call quietly and does nothing.
    """

    __slots__ = ("_closed", "_jobs", "_name", "_on_idle", "_thread", "_unfinished")

    _name: str
    _jobs: queue.SimpleQueue[_Job | None]
    # Reads asked for and not yet finished, oldest first. Touched only on the
    # event loop, so it needs no lock.
    _unfinished: deque[_Job]
    _closed: bool
    _on_idle: Callable[[], None]
    # Started on the first read; ``None`` until then.
    _thread: threading.Thread | None

    def __new__(cls, name: str, on_idle: Callable[[], None]) -> Self:
        """Create a worker whose thread is named after *name*."""
        self = super().__new__(cls)
        self._name = name
        self._jobs = queue.SimpleQueue()
        self._unfinished = deque()
        self._closed = False
        self._on_idle = on_idle
        self._thread = None
        return self

    def stuck_since(self, after: float) -> float | None:
        """Return when the oldest unfinished read was asked for, if *after* seconds ago.

        ``None`` means no read has been unfinished that long (idle, or just
        asked for): the healthy state, not a missing value.
        """
        if not self._unfinished:
            return None
        since = self._unfinished[0].submitted
        return since if time.monotonic() - since >= after else None

    async def run(self, read: Callable[[], None]) -> None:
        """Run *read* on the worker thread and wait for it.

        Returns without running it once the worker is shut down: a late caller
        has nothing to act on, and raising would only surface noise at stop.
        """
        if self._closed:
            return
        job = _Job(read, asyncio.get_running_loop())
        self._start_once()  # before the append: a refused start leaves no read behind
        self._unfinished.append(job)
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
        """Start the thread unless it runs; a refused start is tried again next time.

        The thread is kept only once it has started: the system can refuse one
        for want of resources, and keeping it would stop any later attempt.
        """
        if self._thread is None:
            thread = threading.Thread(target=self._serve, name=self._name, daemon=True)
            thread.start()
            self._thread = thread

    def _serve(self) -> None:
        """Take jobs until shutdown; run in the worker thread."""
        while (job := self._jobs.get()) is not None:
            if not self._closed:
                job.execute()
            job.resolve(self._finish_oldest)

    def _finish_oldest(self) -> None:
        """Drop the read that just finished; runs on the loop that asked for it.

        One thread takes the jobs in order, so the finished one is the oldest.
        """
        self._unfinished.popleft()
        if not self._closed:
            self._on_idle()
