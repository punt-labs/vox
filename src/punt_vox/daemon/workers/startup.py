"""Reconcile durable worker records before making them available to RPCs."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from punt_vox.daemon.workers.discard import WorkerDiscard
from punt_vox.daemon.workers.lifecycle import WorkerLifecycle, WorkerLiveness
from punt_vox.daemon.workers.reaper import WorkerReaper
from punt_vox.daemon.workers.recovery import WorkerRecovery
from punt_vox.daemon.workers.startup_probes import StartupProbes

if TYPE_CHECKING:
    from punt_vox.core.types.worker_cleanup import CleanupReport
    from punt_vox.daemon.hook_sessions import HookContextStore
    from punt_vox.daemon.workers.model import WorkerRecord
    from punt_vox.daemon.workers.records import WorkerRecords
    from punt_vox.daemon.workers.tmux import TmuxWorkerProvider

__all__ = ["WorkerStartup", "WorkerStartupResult"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WorkerStartupResult:
    """Reconciled records, active ones not confirmed live, and the cleanup report."""

    records: list[WorkerRecord]
    unconfirmed: set[str]
    cleanup: CleanupReport


@final
class WorkerStartup:
    """Order liveness reconciliation, recovery and cleanup on daemon boot."""

    __slots__ = ()

    @classmethod
    def run(
        cls,
        records: WorkerRecords,
        store: HookContextStore,
        provider: TmuxWorkerProvider,
    ) -> WorkerStartupResult:
        """Restore active workers and reap orphans without harness cleanup."""
        reconciled, unconfirmed = StartupProbes.run(
            lambda: cls._reconcile(records, store, provider)
        )
        # Cleanup gets its own budget: probing records must not use it up.
        cleanup = StartupProbes.run(
            lambda: WorkerReaper.run(records, provider),
            StartupProbes.CLEANUP_BUDGET_S,
        )
        return WorkerStartupResult(reconciled, unconfirmed, cleanup)

    @classmethod
    def _reconcile(
        cls,
        records: WorkerRecords,
        store: HookContextStore,
        provider: TmuxWorkerProvider,
    ) -> tuple[list[WorkerRecord], set[str]]:
        registered = records.load(strict=False)
        active = [
            record
            for record in registered
            if record.provider == "tmux" and record.state in ("starting", "ready")
        ]
        status = cls._liveness(active, provider)
        reconciled = [
            cls._retire(record, records)
            if status.get(record.id) is WorkerLiveness.EXITED
            else record
            for record in registered
        ]
        WorkerRecovery(store).restore(reconciled)
        confirmed_live = {
            worker_id
            for worker_id, liveness in status.items()
            if liveness is WorkerLiveness.ALIVE
        }
        return reconciled, {record.id for record in active} - confirmed_live

    @staticmethod
    def _liveness(
        active: list[WorkerRecord], provider: TmuxWorkerProvider
    ) -> dict[str, WorkerLiveness]:
        """Probe each active record; one that did not settle in time is absent."""
        return dict(
            StartupProbes.completed(
                active,
                lambda record: (record.id, WorkerLifecycle.probe(record, provider)),
            )
        )

    @staticmethod
    def _retire(record: WorkerRecord, records: WorkerRecords) -> WorkerRecord:
        try:
            retired = WorkerDiscard(record).retire()
            records.save(retired)
            return retired
        except (OSError, ValueError) as exc:
            logger.warning(
                "Worker %s startup retirement not saved (%s)",
                record.id,
                type(exc).__name__,
            )
        return record
