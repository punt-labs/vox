"""Record retryable harness cleanup independently of provider liveness."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Self, final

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
