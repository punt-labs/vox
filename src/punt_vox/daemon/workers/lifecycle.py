"""Provider-neutral lifecycle decisions return new immutable checkpoints."""

from __future__ import annotations

import logging
import subprocess
from dataclasses import replace
from enum import Enum, auto
from typing import Self, final

from punt_vox.daemon.workers.cleanup import WorkerCleanup
from punt_vox.daemon.workers.contracts import HarnessProfile, WorkerProvider
from punt_vox.daemon.workers.discard import WorkerDiscard
from punt_vox.daemon.workers.git_failure import GitFailure
from punt_vox.daemon.workers.model import WorkerRecord

logger = logging.getLogger(__name__)


class WorkerLiveness(Enum):
    """Distinguish provider uncertainty from a confirmed exit."""

    ALIVE = auto()
    EXITED = auto()
    UNKNOWN = auto()


@final
class WorkerLifecycle:
    """Control provider resources separately from durable registry ownership."""

    __slots__ = ("_profiles", "_providers")
    _profiles: dict[str, HarnessProfile]
    _providers: dict[str, WorkerProvider]

    def __new__(
        cls, providers: dict[str, WorkerProvider], profiles: dict[str, HarnessProfile]
    ) -> Self:
        """Bind the same open catalogs used for launch."""
        self = super().__new__(cls)
        self._providers, self._profiles = providers, profiles
        return self

    def observe(self, record: WorkerRecord) -> tuple[WorkerRecord, bool]:
        """Return the snapshot and whether the provider confirmed a live pane."""
        if (
            record.state in ("stopped", "exited")
            or "launch_error" in record.last_report
        ):
            return record, False
        match self.probe(record, self._providers[record.provider]):
            case WorkerLiveness.ALIVE:
                try:
                    return self.report(record), True
                except (
                    OSError,
                    ValueError,
                    RuntimeError,
                    subprocess.SubprocessError,
                ) as exc:
                    logger.warning(
                        "Worker %s progress unavailable (%s)",
                        record.id,
                        type(exc).__name__,
                    )
                    return record, True
            case WorkerLiveness.EXITED:
                return record.retire(), False
            case WorkerLiveness.UNKNOWN:
                return record, False

    @staticmethod
    def probe(record: WorkerRecord, provider: WorkerProvider) -> WorkerLiveness:
        """Use one liveness classification for both boot and worker control."""
        try:
            alive = provider.status(record.session)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            logger.warning(
                "Worker %s provider unavailable (%s)", record.id, type(exc).__name__
            )
            return WorkerLiveness.UNKNOWN
        return WorkerLiveness.ALIVE if alive else WorkerLiveness.EXITED

    def report(self, record: WorkerRecord) -> WorkerRecord:
        """Replace a fresh snapshot without regressing a previously ready phase."""
        report = self._providers[record.provider].progress(
            record.id, self._profiles[record.harness]
        )
        if record.state == "ready" and (
            not report or report == {"session_started": False}
        ):
            return record
        return replace(
            record,
            last_report=report,
            state="ready" if report.get("session_started") else record.state,
        )

    def rollback(self, record: WorkerRecord, error: Exception) -> WorkerRecord:
        """Preserve launch failure while attempting termination and trust cleanup.

        The launch error is recorded as ``"<type>: <message>"``, paths
        scrubbed, so a deadline and an empty task (both ``ValueError``) stay
        distinguishable on the record. The worktree discard is only marked
        here; it runs later, off the actor lock.
        """
        report = {**record.last_report, "launch_error": str(GitFailure(error))}
        try:
            self._providers[record.provider].stop(record.session)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            report["stop_error"] = type(exc).__name__
            logger.warning(
                "Worker %s rollback termination failed: %s",
                record.id,
                GitFailure(exc),
            )
        else:
            record = replace(record, state="stopped")
        cleaned = WorkerCleanup.run(replace(record, last_report=report), self._profiles)
        return WorkerDiscard.mark(cleaned)

    @staticmethod
    def failure_text(exc: Exception) -> str:
        """Return ``"<type>: <message>"`` for a log line, paths scrubbed."""
        return str(GitFailure(exc))

    def terminate(self, record: WorkerRecord) -> WorkerRecord:
        """Stop the provider without performing harness cleanup.

        A discard the rollback skipped or that failed is queued again once
        the stop leaves the worker stopped.
        """
        if record.last_report.get("pane_stop_pending") is True:
            self._providers[record.provider].stop(record.session)
            report = dict(record.last_report)
            del report["pane_stop_pending"]
            record = replace(record, last_report=report)
        if record.state not in ("stopped", "exited"):
            record = self._stop(record)
        return WorkerDiscard.retry(record)

    def _stop(self, record: WorkerRecord) -> WorkerRecord:
        """Stop a live or starting worker and checkpoint its terminal phase."""
        dead = (
            "launch_error" not in record.last_report
            and self.probe(record, self._providers[record.provider])
            is WorkerLiveness.EXITED
        )
        self._providers[record.provider].stop(record.session)
        return replace(
            record,
            state="exited" if dead else "stopped",
            last_report={
                **{k: v for k, v in record.last_report.items() if k != "stop_error"},
                "cleanup_pending": True,
            },
        )
