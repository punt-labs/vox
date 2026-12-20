"""Record a failed launch's worktree discard so it runs off the actor lock."""

from __future__ import annotations

import logging
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING, ClassVar, cast, final

from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.git_failure import GitFailure
from punt_vox.daemon.workers.markers import ReportMarkers

if TYPE_CHECKING:
    from punt_vox.daemon.workers.model import WorkerRecord
    from punt_vox.daemon.workers.policy import WorkerRepoPolicy

logger = logging.getLogger(__name__)


@final
class WorkerDiscard:
    """Manage the pending and outcome markers of a worktree discard.

    The discard itself runs git and removes directories, so it is queued for
    the cleanup thread rather than run under the actor lock. A launch whose
    provider could not be stopped is not terminal: its pane may still be
    live, so no discard is queued and ``discard_skipped`` says why. A skipped
    or failed discard is owed again on the next stop that leaves the worker
    stopped; only ``worktree_discarded`` settles it.
    """

    MARKERS: ClassVar[ReportMarkers] = ReportMarkers(
        "discard_pending",
        "discard_skipped",
        "discard_error",
        "retire_skipped",
        "retire_error",
        "worktree_discarded",
        "discard_steps",
    )
    _UNSETTLED: ClassVar[ReportMarkers] = ReportMarkers(
        "discard_skipped", "discard_error"
    )
    __slots__ = ()

    @classmethod
    def withheld(cls, record: WorkerRecord) -> WorkerRecord:
        """Return the record as a job that must leave the discard alone sees it.

        Settlement folds back only the markers of the debts it ran, so the
        discard markers stripped here stay as they are on the live record.
        """
        if cls.queued(record):
            logger.debug("Worker %s discard withheld from a prompt job", record.id)
        return cls.MARKERS.strip(record)

    @staticmethod
    def done(record: WorkerRecord) -> bool:
        """Check whether the worktree and branch are gone."""
        return record.last_report.get("worktree_discarded") is True

    @classmethod
    def refusal(cls, record: WorkerRecord) -> str:
        """Say why a discard left the worktree in place."""
        for key in (
            "discard_skipped",
            "discard_error",
            "retire_skipped",
            "retire_error",
        ):
            if key in record.last_report:
                return f"{record.last_report[key]}{cls.steps_done(record)}"
        return "the discard has not run yet"

    @staticmethod
    def steps_done(record: WorkerRecord) -> str:
        """Name the steps a failed discard did finish, if any."""
        steps = cast("list[object]", record.last_report.get("discard_steps", []))
        return f" (done: {'; '.join(map(str, steps))})" if steps else ""

    @classmethod
    def request(
        cls, record: WorkerRecord, mode: DiscardMode = DiscardMode.AUTOMATIC
    ) -> WorkerRecord:
        """Queue the discard of a finished worker, whatever ended its launch.

        The pending marker names the mode of the request it belongs to, and
        only a job of that mode runs it: a stop's job that reads the record
        after a retire asked never runs the retire's discard on its own terms.

        Finished means the provider is confirmed gone: the worker is
        ``stopped`` or ``exited`` and owes no pane stop. A worker that is
        still running, or whose pane stop is still owed, is refused so the
        checkout is never deleted under a live session.
        """
        cls.ensure_finished(record)
        return record if cls.done(record) else cls._queue(record, mode)

    @classmethod
    def ensure_finished(cls, record: WorkerRecord) -> None:
        """Refuse a worker that is still running or owes its pane stop."""
        if not cls.finished(record):
            raise ValueError(f"Worker {record.id} is still running; stop it first")

    @staticmethod
    def finished(record: WorkerRecord) -> bool:
        """Check that the provider is confirmed gone and no pane stop is owed."""
        return record.state in ("stopped", "exited") and (
            record.last_report.get("pane_stop_pending") is not True
        )

    @staticmethod
    def queued(record: WorkerRecord) -> bool:
        """Check whether a discard is waiting for the cleanup thread."""
        return "discard_pending" in record.last_report

    @staticmethod
    def unrequested(record: WorkerRecord) -> WorkerRecord:
        """Drop a person's pending request that outlived its job.

        A restart ends the job that carried the request; the person asks
        again. An automatic request stays owed.
        """
        if isinstance(record.last_report.get("discard_pending"), str):
            report = dict(record.last_report)
            del report["discard_pending"]
            return replace(record, last_report=report)
        return record

    @classmethod
    def owed_to(cls, record: WorkerRecord, mode: DiscardMode) -> bool:
        """Check whether the queued discard is the one a job of *mode* asked for."""
        return record.last_report.get("discard_pending") == cls._token(mode)

    @classmethod
    def mark(cls, record: WorkerRecord) -> WorkerRecord:
        """Queue the discard of a stopped launch, or record why it is kept."""
        if record.state != "stopped":
            logger.warning("Worker %s worktree kept: provider stop failed", record.id)
            return cls.MARKERS.replace(
                record, {"discard_skipped": "provider stop failed"}
            )
        return cls._queue(record)

    @classmethod
    def retry(cls, record: WorkerRecord) -> WorkerRecord:
        """Queue a skipped or failed discard again once the worker is terminal.

        Terminal means the provider is confirmed gone: an explicit stop left
        the worker ``stopped``, or startup observed its pane dead and retired
        it to ``exited``. A rollback that could not stop the provider leaves
        ``discard_skipped``; without this a later retire would strand the
        worktree, since nothing else converts the marker into owed work.
        """
        if record.state in ("stopped", "exited") and cls._UNSETTLED.present(record):
            return cls._queue(record)
        return record

    @staticmethod
    def retire(record: WorkerRecord) -> WorkerRecord:
        """Record a confirmed exit; the discard stays owed until the stop lands.

        A dead pane says the worker's own process is gone, not that the
        session was torn down: the retired record carries ``pane_stop_pending``
        and the next terminate runs that stop first, then queues a skipped or
        failed discard through ``retry``. Queueing it here would delete the
        checkout before the stop was confirmed.
        """
        return record.retire()

    @staticmethod
    def _token(mode: DiscardMode) -> bool | str:
        """Name who asked: an automatic request is plain ``True``."""
        return True if mode is DiscardMode.AUTOMATIC else mode.name

    @classmethod
    def _queue(
        cls, record: WorkerRecord, mode: DiscardMode = DiscardMode.AUTOMATIC
    ) -> WorkerRecord:
        """Replace every discard marker with the one that says it is owed.

        A person's pending request is never taken over by an automatic one.
        """
        asked = record.last_report.get("discard_pending")
        if mode is DiscardMode.AUTOMATIC and asked in (
            DiscardMode.RETIRE.name,
            DiscardMode.FORCE.name,
        ):
            return record
        return cls.MARKERS.replace(record, {"discard_pending": cls._token(mode)})

    @classmethod
    def run(
        cls,
        record: WorkerRecord,
        policy: WorkerRepoPolicy,
        *,
        mode: DiscardMode = DiscardMode.AUTOMATIC,
    ) -> WorkerRecord:
        """Discard the worktree and replace the pending marker with the outcome.

        The policy records a git or path failure itself. An OSError,
        ValueError, RuntimeError or SubprocessError that escapes it still
        lands on the record as ``discard_error``, with its traceback in the
        log: the same settlement job may have run harness cleanup, and an
        exception here would lose that outcome with it. A programming error
        (TypeError, KeyError) escapes by design and fails the job.
        """
        try:
            return policy.discard_recorded(cls.MARKERS.strip(record), mode=mode)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            failure = GitFailure(exc)
            logger.warning(
                "Worker %s worktree discard failed: %s",
                record.id,
                failure,
                exc_info=True,
            )
            return cls.MARKERS.replace(record, {mode.marker("error"): str(failure)})
