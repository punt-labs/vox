"""Retire a finished worker: remove its worktree and branch, clear its record."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.workers.branch_status import BranchStatus
from punt_vox.voxd.workers.cleanup import WorkerCleanup
from punt_vox.voxd.workers.consent import DiscardMode
from punt_vox.voxd.workers.discard import WorkerDiscard

if TYPE_CHECKING:
    from concurrent.futures import Future

    from punt_vox.voxd.workers.inventory import WorkerInventory
    from punt_vox.voxd.workers.lifecycle import WorkerLifecycle
    from punt_vox.voxd.workers.model import WorkerRecord
    from punt_vox.voxd.workers.retirement import WorkerRetirement
    from punt_vox.voxd.workers.unsaved_work import UnsavedWork

__all__ = ["FinishedWorkers"]

logger = logging.getLogger(__name__)


@final
class FinishedWorkers:
    """Finish what a stop leaves behind: the checkout, the branch and the record.

    A stop keeps the worker's work product. Retiring is the explicit step
    that discards it, and it removes the record only once the discard has
    landed, so a worktree that could not be removed stays registered with
    the reason and a later retire tries again.
    """

    __slots__ = ("_inventory", "_lifecycle", "_retirement")
    _inventory: WorkerInventory
    _lifecycle: WorkerLifecycle
    _retirement: WorkerRetirement

    def __new__(
        cls,
        inventory: WorkerInventory,
        retirement: WorkerRetirement,
        lifecycle: WorkerLifecycle,
    ) -> Self:
        """Bind the registry's inventory, cleanup queue and provider lifecycle."""
        self = super().__new__(cls)
        self._inventory = inventory
        self._retirement = retirement
        self._lifecycle = lifecycle
        return self

    def request(
        self, worker_id: str, *, mode: DiscardMode = DiscardMode.RETIRE
    ) -> Future[None] | None:  # PY-TS-14: None means nothing was left to queue.
        """Queue the discard of a finished worker; refuse one still running.

        A worker whose pane died owes the stop of its session first, which a
        terminal record carries as ``pane_stop_pending``; it runs here, so
        the checkout is never deleted before the stop is confirmed. Returns
        the job to wait on, also when it is parked behind one already
        running.

        The cleanup job decides whether the work may go: it reads the branch,
        the worktree's ``HEAD`` and the checkout when it runs, right before
        it deletes anything, so nothing the client saw earlier can go stale
        and nothing depends on the client staying connected. Unless *mode*
        is forcing, unmerged commits, uncommitted changes or git-ignored
        files keep the worktree, and the record says which. The mode rides
        with the queued job and nowhere else.
        """
        record = self._settle_owed_stop(worker_id)
        WorkerDiscard.ensure_finished(record)
        self._inventory.update(worker_id, lambda r: WorkerDiscard.request(r, mode))
        return self._retirement.schedule(worker_id, mode=mode)

    def conclude(self, worker_id: str, *, force: bool = False) -> WorkerRecord:
        """Clear the record of a worker whose discard landed, else say why not.

        A harness cleanup that failed keeps the record too: the retry that
        would clear it needs the record. A harness missing from the catalog
        can never clean up, so ``--force`` clears the record anyway and logs
        the trust entry it leaves behind. A parked job that runs after the
        record is gone finds no worker and does nothing.
        """
        record = self._inventory.get(worker_id)
        if not WorkerDiscard.done(record):
            raise ValueError(
                f"Worker {worker_id} kept: {WorkerDiscard.refusal(record)}"
            )
        if WorkerCleanup.pending(record) and not self._forgiven(record, force=force):
            raise ValueError(self._cleanup_refusal(record))
        return self._inventory.forget(worker_id)

    @staticmethod
    def _forgiven(record: WorkerRecord, *, force: bool) -> bool:
        """Check whether ``--force`` clears a harness that can never clean up."""
        if not force or record.last_report.get("cleanup_error") != "KeyError":
            return False
        logger.warning(
            "Worker %s cleared though harness %s is unknown: its trust entry "
            "for %s stays",
            record.id,
            record.harness,
            record.worktree,
        )
        return True

    @staticmethod
    def _cleanup_refusal(record: WorkerRecord) -> str:
        """Say why a failed harness cleanup keeps the record, and what ran."""
        failure = record.last_report.get("cleanup_error", "pending")
        hint = ", or retire it with --force" if failure == "KeyError" else ""
        return (
            f"Worker {record.id} kept: harness cleanup did not finish "
            f"({failure}){WorkerDiscard.steps_done(record)}; "
            f"retire it again to retry{hint}"
        )

    def retire(self, worker_id: str, *, force: bool = False) -> WorkerRecord:
        """Remove a finished worker's worktree and branch and clear its record."""
        job = self.request(
            worker_id, mode=DiscardMode.FORCE if force else DiscardMode.RETIRE
        )
        if job is not None:
            job.result()
        return self.conclude(worker_id, force=force)

    def _settle_owed_stop(self, worker_id: str) -> WorkerRecord:
        """Settle the pane stop a terminal worker owes; leave a live one alone."""
        return self._inventory.update(
            worker_id,
            lambda r: (
                self._lifecycle.terminate(r) if r.state in ("stopped", "exited") else r
            ),
        )

    @staticmethod
    def merge_state(
        record: WorkerRecord,
    ) -> UnsavedWork | None:  # PY-TS-14: None is a worker that is still running.
        """Report whether a finished worker's branch is merged, and what is unsaved.

        Raises:
            ValueError: If git cannot answer for the worker's repository.
        """
        if record.state not in ("stopped", "exited"):
            return None
        return FinishedWorkers._unsaved(record)

    @staticmethod
    def _unsaved(record: WorkerRecord) -> UnsavedWork:
        """Ask git what the worker's branch and checkout hold unmerged."""
        return BranchStatus.unsaved(
            Path(record.project), Path(record.worktree), record.branch
        )
