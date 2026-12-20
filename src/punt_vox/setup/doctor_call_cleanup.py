"""Doctor check for the daemon's startup cleanup of leftover worker resources."""

from __future__ import annotations

from typing import Self, final

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.worker_cleanup import CleanupReport
from punt_vox.setup.doctor_daemon_answer import DaemonAnswer
from punt_vox.setup.doctor_result import OK, WARN, CheckResult

__all__ = ["WorkerCleanupCheck"]


@final
class WorkerCleanupCheck:
    """Ask the daemon whether it removed what an earlier daemon left behind."""

    __slots__ = ("_answer",)
    _answer: DaemonAnswer

    def __new__(cls) -> Self:
        """Bind the daemon request that returns the cleanup report."""
        self = super().__new__(cls)
        self._answer = DaemonAnswer("worker", "cleanup", timeout=10)
        return self

    def run(self) -> CheckResult:
        """Report a finished startup cleanup, or each step that did not run."""
        try:
            report = CleanupReport.from_wire(self._answer.fetch())
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            return self._warn(self._answer.reason(exc))
        except ValueError as exc:
            return self._warn(str(exc))
        if report.finished():
            return CheckResult.of(
                OK, "Worker cleanup: finished at daemon start", required=False
            )
        return self._warn("; ".join(report.problems))

    @staticmethod
    def _warn(reason: str) -> CheckResult:
        return CheckResult.of(WARN, f"Worker cleanup: {reason}", required=False)
