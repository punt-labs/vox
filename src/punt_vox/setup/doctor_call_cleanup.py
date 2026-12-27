"""Doctor check for the daemon's startup cleanup of leftover worker resources."""

from __future__ import annotations

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.worker_cleanup import CleanupReport
from punt_vox.setup.doctor_daemon_answer import DaemonAnswer
from punt_vox.setup.doctor_result import OK, WARN, CheckResult

__all__ = ["worker_cleanup_check"]


def worker_cleanup_check() -> CheckResult:
    """Report a finished startup cleanup, or each step that did not run.

    The daemon is asked whether it removed what an earlier daemon left behind.
    """
    answer = DaemonAnswer("worker", "cleanup", timeout=10)
    try:
        report = CleanupReport.from_wire(answer.fetch())
    except (VoxdConnectionError, VoxdProtocolError) as exc:
        return _warn(answer.reason(exc))
    except ValueError as exc:
        return _warn(str(exc))
    if report.finished():
        return CheckResult.of(
            OK, "Worker cleanup: finished at daemon start", required=False
        )
    return _warn("; ".join(report.problems))


def _warn(reason: str) -> CheckResult:
    return CheckResult.of(WARN, f"Worker cleanup: {reason}", required=False)
