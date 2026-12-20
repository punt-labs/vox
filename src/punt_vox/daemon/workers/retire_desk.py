"""Run each worker's retires one at a time, and finish each whatever the caller does."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final
from weakref import WeakValueDictionary

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from punt_vox.daemon.workers.types import RetireReport

__all__ = ["RetireDesk"]

logger = logging.getLogger(__name__)


@final
class RetireDesk:
    """Serialize a worker's retires and keep a started one running to its end.

    One retire is in flight per worker. A later caller waits its turn and
    then reads the record as the earlier retire left it, so each reply is the
    outcome of that caller's own request. A retire runs as a task the reply
    only waits on: a reply cancelled mid-cleanup leaves the retire finishing
    its last step, so a deleted worktree never keeps a record that lists it.
    """

    __slots__ = ("_locks", "_tasks")
    _locks: WeakValueDictionary[str, asyncio.Lock]
    _tasks: set[asyncio.Task[RetireReport]]

    def __new__(cls) -> Self:
        """Start with no retire in flight."""
        self = super().__new__(cls)
        self._locks = WeakValueDictionary()
        self._tasks = set()
        return self

    async def run(
        self, worker_id: str, retire: Callable[[], Awaitable[RetireReport]]
    ) -> RetireReport:
        """Run *retire* in the worker's turn, shielded from the reply's cancellation."""
        task = asyncio.ensure_future(self._in_turn(worker_id, retire))
        self._tasks.add(task)
        task.add_done_callback(self._reap)
        return await asyncio.shield(task)

    async def _in_turn(
        self, worker_id: str, retire: Callable[[], Awaitable[RetireReport]]
    ) -> RetireReport:
        """Hold the worker's lock for the whole retire; it lives only while held."""
        lock = self._locks.get(worker_id)
        if lock is None:
            lock = self._locks[worker_id] = asyncio.Lock()
        async with lock:
            return await retire()

    def _reap(self, task: asyncio.Task[RetireReport]) -> None:
        """Forget a finished retire and read its outcome, so none goes unretrieved."""
        self._tasks.discard(task)
        if task.cancelled():
            return
        failure = task.exception()
        if failure is not None and not isinstance(failure, ValueError):
            # A refusal reaches its caller; anything else may have no caller
            # left (a cancelled reply), so the log is its only trace.
            logger.warning("A retire ended in %r", failure, exc_info=failure)
