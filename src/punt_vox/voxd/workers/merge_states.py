"""Probe every finished worker's merge state for a listing, within one budget."""

from __future__ import annotations

import asyncio
import logging
import subprocess
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.workers.git_failure import GitFailure
from punt_vox.voxd.workers.unsaved_work import UnsavedWork

if TYPE_CHECKING:
    from punt_vox.voxd.workers.finished import FinishedWorkers
    from punt_vox.voxd.workers.model import WorkerRecord
    from punt_vox.voxd.workers.types import WorkerPayload

logger = logging.getLogger(__name__)


@final
class MergeStates:
    """What git said of each finished worker's branch before the budget ran out.

    Records that need no git, the running workers, are never probed. A probe
    still running when the budget ends lists as unknown: the listing answers
    on time, and the reason says so.
    """

    __slots__ = ("_budget", "_probes")
    _budget: float
    _probes: dict[str, asyncio.Task[UnsavedWork | str]]

    def __new__(
        cls, budget: float, probes: dict[str, asyncio.Task[UnsavedWork | str]]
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
        probes = {
            record.id: asyncio.ensure_future(
                asyncio.to_thread(cls._ask, finishing, record)
            )
            for record in filter(cls._finished, records)
        }
        if probes:
            await asyncio.wait(probes.values(), timeout=budget)
        return cls(budget, probes)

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

    def _state(self, probe: asyncio.Task[UnsavedWork | str]) -> UnsavedWork | str:
        """Read a finished probe, or say that git did not answer in time."""
        if probe.done():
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
