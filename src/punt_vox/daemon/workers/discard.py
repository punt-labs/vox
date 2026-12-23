"""Record a failed launch's worktree discard so it runs off the actor lock."""

from __future__ import annotations

import logging
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING, ClassVar, Self, cast, final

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
    __slots__ = ("_record",)
    _record: WorkerRecord

    def __new__(cls, record: WorkerRecord) -> Self:
        """Hold the record whose discard markers this reads and replaces."""
        self = super().__new__(cls)
        self._record = record
        return self

    def withheld(self) -> WorkerRecord:
        """Return the record as a job that must leave the discard alone sees it.

        Settlement folds back only the markers of the debts it ran, so the
        discard markers stripped here stay as they are on the live record.
        """
        if self.queued():
            logger.debug(
                "Worker %s discard withheld from a prompt job", self._record.id
            )
        return self.MARKERS.strip(self._record)

    def done(self) -> bool:
        """Check whether the worktree and branch are gone."""
        return self._record.last_report.get("worktree_discarded") is True

    def refusal(self) -> str:
        """Say why a discard left the worktree in place."""
        for key in (
            "discard_skipped",
            "discard_error",
            "retire_skipped",
            "retire_error",
        ):
            if key in self._record.last_report:
                return f"{self._record.last_report[key]}{self.steps_done()}"
        return "the discard has not run yet"

    def steps_done(self) -> str:
        """Name the steps a failed discard did finish, if any."""
        steps = cast("list[object]", self._record.last_report.get("discard_steps", []))
        return f" (done: {'; '.join(map(str, steps))})" if steps else ""

    def request(self, mode: DiscardMode = DiscardMode.AUTOMATIC) -> WorkerRecord:
        """Queue the discard of a finished worker, whatever ended its launch.

        The pending marker names the mode of the request it belongs to, and
        only a job of that mode runs it: a stop's job that reads the record
        after a retire asked never runs the retire's discard on its own terms.

        Finished means the provider is confirmed gone: the worker is
        ``stopped`` or ``exited`` and owes no pane stop. A worker that is
        still running, or whose pane stop is still owed, is refused so the
        checkout is never deleted under a live session.
        """
        self.ensure_finished()
        return self._record if self.done() else self._queue(mode)

    def ensure_finished(self) -> None:
        """Refuse a worker that is still running or owes its pane stop."""
        if not self.finished():
            raise ValueError(
                f"Worker {self._record.id} is still running; stop it first"
            )

    def finished(self) -> bool:
        """Check that the provider is confirmed gone and no pane stop is owed."""
        return self._record.state in ("stopped", "exited") and (
            self._record.last_report.get("pane_stop_pending") is not True
        )

    def queued(self) -> bool:
        """Check whether a discard is waiting for the cleanup thread."""
        return "discard_pending" in self._record.last_report

    def unrequested(self) -> WorkerRecord:
        """Drop a person's pending request that outlived its job.

        A restart ends the job that carried the request; the person asks
        again. An automatic request stays owed.
        """
        if isinstance(self._record.last_report.get("discard_pending"), str):
            report = dict(self._record.last_report)
            del report["discard_pending"]
            return replace(self._record, last_report=report)
        return self._record

    def owed_to(self, mode: DiscardMode) -> bool:
        """Check whether the queued discard is the one a job of *mode* asked for."""
        return self._record.last_report.get("discard_pending") == self._token(mode)

    def mark(self) -> WorkerRecord:
        """Queue the discard of a stopped launch, or record why it is kept."""
        if self._record.state != "stopped":
            logger.warning(
                "Worker %s worktree kept: provider stop failed", self._record.id
            )
            return self.MARKERS.replace(
                self._record, {"discard_skipped": "provider stop failed"}
            )
        return self._queue()

    def retry(self) -> WorkerRecord:
        """Queue a skipped or failed discard again once the worker is terminal.

        Terminal means the provider is confirmed gone: an explicit stop left
        the worker ``stopped``, or startup observed its pane dead and retired
        it to ``exited``. A rollback that could not stop the provider leaves
        ``discard_skipped``; without this a later retire would strand the
        worktree, since nothing else converts the marker into owed work.
        """
        if self._record.state in ("stopped", "exited") and self._UNSETTLED.present(
            self._record
        ):
            return self._queue()
        return self._record

    def retire(self) -> WorkerRecord:
        """Record a confirmed exit; the discard stays owed until the stop lands.

        A dead pane says the worker's own process is gone, not that the
        session was torn down: the retired record carries ``pane_stop_pending``
        and the next terminate runs that stop first, then queues a skipped or
        failed discard through ``retry``. Queueing it here would delete the
        checkout before the stop was confirmed.
        """
        return self._record.retire()

    @staticmethod
    def _token(mode: DiscardMode) -> bool | str:
        """Name who asked: an automatic request is plain ``True``."""
        return True if mode is DiscardMode.AUTOMATIC else mode.name

    def _queue(self, mode: DiscardMode = DiscardMode.AUTOMATIC) -> WorkerRecord:
        """Replace every discard marker with the one that says it is owed.

        A person's pending request is never taken over by an automatic one.
        """
        asked = self._record.last_report.get("discard_pending")
        if mode is DiscardMode.AUTOMATIC and asked in (
            DiscardMode.RETIRE.name,
            DiscardMode.FORCE.name,
        ):
            return self._record
        return self.MARKERS.replace(
            self._record, {"discard_pending": self._token(mode)}
        )

    def run(
        self,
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
            return policy.discard_recorded(self.MARKERS.strip(self._record), mode=mode)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            failure = GitFailure(exc)
            logger.warning(
                "Worker %s worktree discard failed: %s",
                self._record.id,
                failure,
                exc_info=True,
            )
            return self.MARKERS.replace(
                self._record, {mode.marker("error"): str(failure)}
            )
