"""Retire a finished worker: remove its worktree and branch, clear its record."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.workers.discard import WorkerDiscard

if TYPE_CHECKING:
    from concurrent.futures import Future

    from punt_vox.voxd.workers.inventory import WorkerInventory
    from punt_vox.voxd.workers.lifecycle import WorkerLifecycle
    from punt_vox.voxd.workers.model import WorkerRecord
    from punt_vox.voxd.workers.retirement import WorkerRetirement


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
        self, worker_id: str
    ) -> Future[None] | None:  # PY-TS-14: None means the lane reruns the request.
        """Queue the discard of a finished worker; refuse one still running.

        A worker whose pane died owes the stop of its session first, which a
        terminal record carries as ``pane_stop_pending``; it runs here, so
        the checkout is never deleted before the stop is confirmed. Returns
        the job to wait on, or ``None`` when the lane already runs a job for
        this worker and will rerun the request when it ends.
        """
        self._inventory.update(worker_id, self._owed_stop)
        self._inventory.update(worker_id, WorkerDiscard.request)
        return self._retirement.schedule(worker_id)

    def conclude(self, worker_id: str) -> WorkerRecord:
        """Clear the record of a worker whose discard landed, else say why not."""
        record = self._inventory.get(worker_id)
        if not WorkerDiscard.done(record):
            raise ValueError(
                f"Worker {worker_id} kept: {WorkerDiscard.refusal(record)}"
            )
        return self._inventory.forget(worker_id)

    def retire(self, worker_id: str) -> WorkerRecord:
        """Remove a finished worker's worktree and branch and clear its record."""
        job = self.request(worker_id)
        if job is not None:
            job.result()
        return self.conclude(worker_id)

    def _owed_stop(self, record: WorkerRecord) -> WorkerRecord:
        """Settle the pane stop a terminal worker owes; leave a live one alone."""
        if record.state in ("stopped", "exited"):
            return self._lifecycle.terminate(record)
        return record
