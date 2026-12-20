"""Probe every finished worker's merge state for a listing, within one budget."""

from __future__ import annotations

import asyncio
import logging
import subprocess
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING, ClassVar, Final, Self, final

from punt_vox.daemon.workers.git_failure import GitFailure
from punt_vox.daemon.workers.unsaved_work import UnsavedWork

if TYPE_CHECKING:
    from punt_vox.daemon.workers.finished import FinishedWorkers
    from punt_vox.daemon.workers.model import WorkerRecord
    from punt_vox.daemon.workers.types import WorkerPayload

logger = logging.getLogger(__name__)

# Four git probes at a time, whatever the number of workers or listings.
_PROBE_THREADS: Final = 4


@final
class MergeStates:
    """What git said of each finished worker's branch before the budget ran out.

    Records that need no git, the running workers, are never probed. A probe
    still running when the budget ends lists as unknown: the listing answers
    on time, and the reason says so. The probes share one small pool, a probe
    still running is reused by the next listing instead of starting another,
    and one that has not started when the budget ends is cancelled, so a hung
    git never piles up work behind it.
    """

    _POOL: ClassVar[ThreadPoolExecutor] = ThreadPoolExecutor(
        max_workers=_PROBE_THREADS, thread_name_prefix="vox-merge-state"
    )
    _started: ClassVar[dict[str, Future[UnsavedWork | str]]] = {}
    # How many listings are waiting on each worker's probe right now.
    _waiting: ClassVar[Counter[str]] = Counter()

    __slots__ = ("_budget", "_probes")
    _budget: float
    _probes: dict[str, Future[UnsavedWork | str]]

    def __new__(
        cls, budget: float, probes: dict[str, Future[UnsavedWork | str]]
    ) -> Self:
        """Bind the probes started and the budget they shared."""
        self = super().__new__(cls)
        self._budget = budget
        self._probes = probes
        return self

    @classmethod
    async def probe(
        cls, finishing: FinishedWorkers, records: list[WorkerRecord], budget: float
    ) -> Self:
        """Start one probe per finished worker and wait for them all, up to *budget*."""
        cls._started = {k: f for k, f in cls._started.items() if not f.done()}
        probes = {
            record.id: cls._running(finishing, record)
            for record in filter(cls._finished, records)
        }
        cls._waiting.update(probes.keys())
        try:
            await cls._wait(list(probes.values()), budget)
        finally:
            cls._release(probes)
        return cls(budget, probes)

    @staticmethod
    async def _wait(probes: list[Future[UnsavedWork | str]], budget: float) -> None:
        """Wait for the probes up to *budget*."""
        if probes:
            await asyncio.wait(
                [asyncio.wrap_future(probe) for probe in probes], timeout=budget
            )

    @classmethod
    def _release(cls, probes: dict[str, Future[UnsavedWork | str]]) -> None:
        """Stop waiting; cancel a probe not yet started only if no one else waits."""
        cls._waiting.subtract(probes.keys())
        for worker_id, probe in probes.items():
            if cls._waiting[worker_id] <= 0:
                del cls._waiting[worker_id]
                probe.cancel()

    @classmethod
    def _running(
        cls, finishing: FinishedWorkers, record: WorkerRecord
    ) -> Future[UnsavedWork | str]:
        """Reuse the worker's probe if git is still answering it, else start one."""
        probe = cls._started.get(record.id)
        if probe is None:
            probe = cls._POOL.submit(cls._ask, finishing, record)
            cls._started[record.id] = probe
        return probe

    def annotate(self, payload: WorkerPayload) -> WorkerPayload:
        """Say whether the worker's branch is merged, or why that is unknown."""
        probe = self._probes.get(payload["id"])
        if probe is None:
            return payload
        state = self._state(probe)
        if isinstance(state, UnsavedWork):
            payload["branch_merged"] = state.merged
            payload["unmerged_commits"] = state.commits
        else:
            payload["branch_merged"] = None
            payload["merge_state_error"] = state
        return payload

    def _state(self, probe: Future[UnsavedWork | str]) -> UnsavedWork | str:
        """Read a finished probe, or say that git did not answer in time."""
        if probe.done() and not probe.cancelled():
            return probe.result()
        return f"git did not answer within {self._budget:g} s"

    @staticmethod
    def _finished(record: WorkerRecord) -> bool:
        """Check whether the record is of a worker with a branch to ask about."""
        return record.state in ("stopped", "exited")

    @staticmethod
    def _ask(finishing: FinishedWorkers, record: WorkerRecord) -> UnsavedWork | str:
        """Ask git; the reason it could not say is the answer."""
        try:
            return finishing.merge_state(record) or "the worker is not finished"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            failure = GitFailure(exc)
            logger.warning("Worker %s merge state unavailable: %s", record.id, failure)
            return failure.reason
