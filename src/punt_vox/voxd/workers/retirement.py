"""Schedule trust cleanup independently of worker snapshots and hook delivery."""

from __future__ import annotations

import logging
import subprocess
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.workers.cleanup_queue import WorkerCleanupQueue
from punt_vox.voxd.workers.consent import DiscardConsent
from punt_vox.voxd.workers.discard import WorkerDiscard
from punt_vox.voxd.workers.git_failure import GitFailure
from punt_vox.voxd.workers.settlement import SettledDebts, WorkerSettlement

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future

    from punt_vox.voxd.workers.contracts import HarnessProfile
    from punt_vox.voxd.workers.inventory import WorkerInventory
    from punt_vox.voxd.workers.lifecycle import WorkerLifecycle
    from punt_vox.voxd.workers.model import WorkerRecord
    from punt_vox.voxd.workers.policy import WorkerRepoPolicy

logger = logging.getLogger(__name__)


@final
class WorkerRetirement:
    """Run terminal cleanup once per worker and checkpoint its outcome."""

    __slots__ = ("_consent", "_executor", "_inventory", "_release", "_settlement")
    _consent: DiscardConsent
    _executor: WorkerCleanupQueue
    _inventory: WorkerInventory
    _release: Callable[[str], None]
    _settlement: WorkerSettlement

    def __new__(cls, settlement: WorkerSettlement, inventory: WorkerInventory) -> Self:
        """Use one background writer for harness cleanup and worktree discard."""
        self = super().__new__(cls)
        self._settlement = settlement
        self._inventory = inventory
        self._executor = WorkerCleanupQueue()
        self._consent = DiscardConsent()
        self._release = lambda _worker: None
        return self

    @classmethod
    def for_registry(
        cls,
        profiles: dict[str, HarnessProfile],
        policy: WorkerRepoPolicy,
        inventory: WorkerInventory,
    ) -> Self:
        """Build the retirement over the debts the registry's catalogs settle."""
        return cls(WorkerSettlement(profiles, policy), inventory)

    def release_with(self, release: Callable[[str], None]) -> None:
        """Bind the actor-owned retention transition, not a cleanup job."""
        self._release = release

    def schedule(
        self,
        worker_id: str,
        *,
        withhold_discard: bool = False,
        force: bool = False,
    ) -> Future[None] | None:  # PY-TS-14: no future without a newly queued job.
        """Queue terminal cleanup without waiting for a config file lease.

        A job that withholds the discard settles harness cleanup only. A
        *force* request lets the next job that runs for this worker discard
        unsaved work, and the caller gets the job to wait on even when it is
        parked behind one already running. The consent lives here, in memory,
        and the job that takes it spends it: a request that never ran, or a
        daemon that restarted, never leaves a forced discard waiting for the
        next ordinary stop.
        """
        record = self._inventory.get(worker_id)
        if record.state not in ("exited", "stopped") or not self._settlement.owed(
            record
        ):
            return None
        if force:
            self._consent.arm(worker_id)
        job = self._executor.submit(
            worker_id,
            lambda: self._cleanup(worker_id, withhold_discard=withhold_discard),
            join=force,
        )
        if force and job is None:
            self._consent.disarm(worker_id)  # a closed queue will never spend it
        return job

    def schedule_prompt(
        self, worker_id: str
    ) -> Future[None] | None:  # PY-TS-14: no future unless the job settles promptly.
        """Queue terminal cleanup; return the job only when a reply can wait on it.

        Harness cleanup is quick. A retried worktree discard is up to six git
        calls at 20 s each, against a client budget of seconds, so its job is
        queued but withheld: the record reports ``discard_pending`` and the
        outcome lands on it once the queue has run the discard.

        The decision is read once, before the job is queued, and a prompt job
        is bound to it: it settles harness cleanup only, so a discard marked
        afterwards waits for the rerun its own stop queues and never grows the
        job this reply awaits.
        """
        is_prompt = self._settlement.prompt(self._inventory.get(worker_id))
        job = self.schedule(worker_id, withhold_discard=is_prompt)
        return job if is_prompt else None

    def cleanup_idle(self) -> bool:
        """Check whether all scheduled cleanup has settled."""
        return self._executor.is_idle()

    def shutdown(self) -> None:
        """Stop accepting cleanup and discard work that has not started."""
        self._executor.shutdown()

    def observe(
        self,
        record: WorkerRecord,
        lifecycle: WorkerLifecycle,
    ) -> WorkerRecord:
        """Checkpoint confirmed death and enqueue cleanup without awaiting it."""
        try:
            observed, alive = lifecycle.observe(record)
        except (
            KeyError,
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
        ) as exc:
            logger.warning(
                "Worker %s reconciliation unavailable: %s", record.id, GitFailure(exc)
            )
            return record
        if alive:
            self._inventory.confirm(record.id)
        elif observed.state == "exited" and record.state != "exited":
            observed = WorkerDiscard.retry(observed)
            self._retire(observed)
        return observed

    def _retire(self, observed: WorkerRecord) -> None:
        """Checkpoint a newly confirmed exit, then release it and queue cleanup."""
        self._inventory.close(observed.id)
        try:
            self._inventory.save(observed)
        except (OSError, ValueError) as exc:
            logger.warning(
                "Worker %s retirement not saved: %s", observed.id, GitFailure(exc)
            )
            return
        self._release(observed.id)
        self.schedule(observed.id)

    def _cleanup(self, worker_id: str, *, withhold_discard: bool) -> None:
        """Settle the debts owed when this job starts, minus a withheld discard.

        A job that withholds the discard settles harness cleanup only. A stop
        that marks a further debt while this job runs has its request rerun
        by the queue as a job of its own once this one ends. That keeps a
        reply waiting on this job bound to the work it was queued for: a
        harness cleanup never grows into a discard of up to six git calls.

        The discard a job ran is irreversible, so the record is the only
        trace of its outcome. A save that fails after it names the worker
        and the failure, not just the exception type.
        """
        try:
            self._settle_owed(worker_id, withhold_discard=withhold_discard)
        except (OSError, ValueError) as exc:
            logger.warning(
                "Worker %s settlement outcome not saved: %s", worker_id, GitFailure(exc)
            )

    def _settle_owed(self, worker_id: str, *, withhold_discard: bool) -> None:
        """Spend any consent, then settle what the record owes right now."""
        force = self._consent.spend(worker_id)
        record = self._inventory.get(worker_id)
        seen = (
            WorkerDiscard.withheld(record) if withhold_discard and not force else record
        )
        if self._settlement.owed(seen):
            self._checkpoint(worker_id, self._settlement.settle(seen, force=force))

    def _checkpoint(self, worker_id: str, settled: SettledDebts) -> WorkerRecord:
        """Fold the settled markers onto the newest record and save it.

        The inventory folds, saves and, when the save fails, remembers under
        its own lock, so a concurrent stop's marker is never overwritten by
        a stale copy and a failed save never masks the fold.
        """
        return self._inventory.update(worker_id, settled.fold)
