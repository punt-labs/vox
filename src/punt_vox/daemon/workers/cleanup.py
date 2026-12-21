"""Record retryable harness cleanup independently of provider liveness."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.discard import WorkerDiscard
from punt_vox.daemon.workers.markers import ReportMarkers

if TYPE_CHECKING:
    from punt_vox.daemon.workers.contracts import HarnessProfile
    from punt_vox.daemon.workers.model import WorkerRecord

logger = logging.getLogger(__name__)


@final
class WorkerCleanup:
    """Manage pending and failed cleanup markers for a terminal worktree."""

    MARKERS: ClassVar[ReportMarkers] = ReportMarkers("cleanup_pending", "cleanup_error")
    __slots__ = ("_record",)
    _record: WorkerRecord

    def __new__(cls, record: WorkerRecord) -> Self:
        """Track the cleanup owed by *record*."""
        self = super().__new__(cls)
        self._record = record
        return self

    def pending(self) -> bool:
        """Check whether explicit stop still owes harness cleanup."""
        return self.MARKERS.present(self._record)

    def run(self, profiles: dict[str, HarnessProfile]) -> WorkerRecord:
        """Remove temporary harness state while keeping the worktree."""
        record = self._record
        try:
            profiles[record.harness].cleanup(Path(record.worktree))
        except (
            KeyError,
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
        ) as exc:
            logger.warning("Worker cleanup failed (%s)", type(exc).__name__)
            return record.with_cleanup_error(type(exc).__name__)
        return self.MARKERS.strip(record)

    def forgiven(self, mode: DiscardMode) -> bool:
        """Check whether ``--force`` clears a harness that can never clean up."""
        record = self._record
        if (mode, record.cleanup_error) != (DiscardMode.FORCE, "KeyError"):
            return False
        logger.warning(
            "Worker %s cleared though harness %s is unknown: its trust entry "
            "for %s stays",
            record.id,
            record.harness,
            record.worktree,
        )
        return True

    def refusal(self) -> str:
        """Say why a failed harness cleanup keeps the record, and what ran."""
        record = self._record
        failure = record.last_report.get("cleanup_error", "pending")
        hint = ", or retire it with --force" if failure == "KeyError" else ""
        return (
            f"Worker {record.id} kept: harness cleanup did not finish "
            f"({failure}){WorkerDiscard(record).steps_done()}; "
            f"retire it again to retry{hint}"
        )
