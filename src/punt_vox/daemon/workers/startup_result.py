"""What one daemon startup restored and what its cleanup left undone."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from punt_vox.core.types.worker_cleanup import CleanupReport
    from punt_vox.daemon.workers.model import WorkerRecord

__all__ = ["WorkerStartupResult"]


@dataclass(frozen=True, slots=True)
class WorkerStartupResult:
    """Reconciled records, active ones not confirmed live, and the cleanup report."""

    records: list[WorkerRecord]
    unconfirmed: set[str]
    cleanup: CleanupReport
