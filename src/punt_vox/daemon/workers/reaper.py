"""Clean only positively identified artifacts owned by this worker registry."""

from __future__ import annotations

import enum
import logging
import subprocess
from typing import TYPE_CHECKING, final
from uuid import UUID

from punt_vox.core.types.worker_cleanup import CleanupReport
from punt_vox.daemon.workers.broker_reaper import BrokerReaper
from punt_vox.daemon.workers.command import WorkerCommand
from punt_vox.daemon.workers.command_timeout import WorkerCommandTimeoutError
from punt_vox.daemon.workers.pane_exit_timeout import PaneExitTimeoutError
from punt_vox.daemon.workers.startup_probes import StartupProbes
from punt_vox.daemon.workers.tmux_probe import TmuxProbe

if TYPE_CHECKING:
    from punt_vox.daemon.workers.records import WorkerRecords
    from punt_vox.daemon.workers.tmux import TmuxWorkerProvider

logger = logging.getLogger(__name__)

_DIAGNOSTIC_CHARS = 80


class _Reaped(enum.Enum):
    """How far one tmux session got through cleanup."""

    CHECKED = "checked"
    UNVERIFIED = "unverified"
    STOP_UNCONFIRMED = "stop unconfirmed"
    STOP_FAILED = "stop failed"


@final
class WorkerReaper:
    """Find orphan sessions within this registry's dedicated tmux ownership."""

    __slots__ = ()

    @classmethod
    def run(cls, records: WorkerRecords, provider: TmuxWorkerProvider) -> CleanupReport:
        """Clean stale launch resources without opening any Claude config.

        A step that fails is logged and the next one still runs; the report
        names every step that did not run or did not finish.
        """
        report = CleanupReport()
        try:
            report = cls._sessions(records, provider)
        except (OSError, RuntimeError) as exc:
            logger.warning("Worker session reaper unavailable (%s)", type(exc).__name__)
            report = CleanupReport(
                (f"orphan session cleanup did not run ({type(exc).__name__})",)
            )
        try:
            sweep = BrokerReaper.run(records.namespace)
        except OSError as exc:
            logger.warning("Worker broker reaper unavailable (%s)", type(exc).__name__)
            return report.and_then(
                CleanupReport((f"broker cleanup did not run ({type(exc).__name__})",))
            )
        return report.and_then(sweep.report())

    @classmethod
    def _sessions(
        cls, records: WorkerRecords, provider: TmuxWorkerProvider
    ) -> CleanupReport:
        listed = WorkerCommand("list-sessions", "-F", "#{session_name}").run(
            check=False
        )
        if listed.returncode and not cls._server_absent(listed):
            return cls._listing_failed(listed)
        handles = listed.stdout.splitlines()
        # Each job records how far it got, so a job still running at the
        # deadline is told apart from one that never started.
        progress: dict[str, _Reaped] = {}
        StartupProbes.completed(
            handles,
            lambda handle: cls._reap_session(records, provider, handle, progress),
        )
        return cls._tally(len(handles), list(dict(progress).values()))

    @staticmethod
    def _listing_failed(listed: subprocess.CompletedProcess[str]) -> CleanupReport:
        """Report a tmux failure with the first line tmux gave for it."""
        reason = WorkerReaper._diagnostic(listed)
        logger.warning(
            "Worker session reaper: tmux list-sessions failed (rc=%s): %s",
            listed.returncode,
            reason,
        )
        suffix = f": {reason}" if reason else ""
        return CleanupReport(
            (f"tmux list-sessions failed (rc={listed.returncode}){suffix}",)
        )

    @staticmethod
    def _tally(total: int, outcomes: list[_Reaped]) -> CleanupReport:
        """Name each way a session fell short; sessions never settled count too."""
        unchecked = (total - len(outcomes)) + outcomes.count(_Reaped.UNVERIFIED)
        unconfirmed = outcomes.count(_Reaped.STOP_UNCONFIRMED)
        unstopped = outcomes.count(_Reaped.STOP_FAILED)
        lines = (
            (
                unchecked,
                (
                    f"{unchecked} of {total} tmux sessions were not checked "
                    "(budget ran out or tmux did not answer)"
                ),
            ),
            (
                unconfirmed,
                (
                    f"{unconfirmed} orphan sessions were stopped but their exit "
                    "was not confirmed"
                ),
            ),
            (unstopped, f"{unstopped} orphan sessions could not be stopped"),
        )
        return CleanupReport(tuple(text for count, text in lines if count))

    @staticmethod
    def _diagnostic(result: subprocess.CompletedProcess[str]) -> str:
        """Return tmux's first stderr line, printable and at most 80 characters."""
        first = next((ln for ln in result.stderr.splitlines() if ln.strip()), "")
        return "".join(filter(str.isprintable, first)).strip()[:_DIAGNOSTIC_CHARS]

    @staticmethod
    def _server_absent(result: subprocess.CompletedProcess[str]) -> bool:
        """Return whether a failed tmux command only found no server or session."""
        try:
            return TmuxProbe(result).missing()
        except RuntimeError:
            return False

    @classmethod
    def _reap_session(
        cls,
        records: WorkerRecords,
        provider: TmuxWorkerProvider,
        handle: str,
        progress: dict[str, _Reaped],
    ) -> None:
        """Check *handle*, stop it if it is this registry's orphan, record how far.

        Any failure for one handle is contained here, so the remaining
        handles and the broker cleanup still run. The stop is recorded as
        unconfirmed before it starts: a job cut off mid-stop leaves that mark.
        """
        try:
            orphan = cls._orphan(records, handle)
        except Exception:
            logger.exception("Worker session %s could not be checked", handle)
            progress[handle] = _Reaped.UNVERIFIED
            return
        if not orphan:
            progress[handle] = _Reaped.CHECKED
            return
        progress[handle] = _Reaped.STOP_UNCONFIRMED
        progress[handle] = cls._stop(provider, handle)

    @staticmethod
    def _stop(provider: TmuxWorkerProvider, handle: str) -> _Reaped:
        """Stop an orphan and say whether that was seen through."""
        try:
            provider.stop(handle)
        except (TimeoutError, PaneExitTimeoutError, WorkerCommandTimeoutError) as exc:
            # Whatever timed out (the probe budget, a tmux command, the pane
            # wait), the stop may or may not have been delivered: the session
            # may be gone, but this pass could not see it.
            logger.warning(
                "Worker orphan %s stop not confirmed (%s)", handle, type(exc).__name__
            )
            return _Reaped.STOP_UNCONFIRMED
        except Exception as exc:
            logger.exception(
                "Worker orphan %s not reaped (%s)", handle, type(exc).__name__
            )
            return _Reaped.STOP_FAILED
        return _Reaped.CHECKED

    @classmethod
    def _orphan(cls, records: WorkerRecords, handle: str) -> bool:
        prefix = "vox-worker-"
        try:
            worker_id = str(UUID(handle.removeprefix(prefix)))
        except ValueError:
            return False
        if handle != prefix + worker_id or records.protects_session(worker_id):
            return False
        return cls._claims(records, handle, worker_id)

    @staticmethod
    def _claims(records: WorkerRecords, handle: str, worker_id: str) -> bool:
        """Return whether the session's owner variable names this registry.

        A session without the variable is not ours. Any other tmux failure
        raises, so it is never counted as checked.
        """
        owner = WorkerCommand(
            "show-environment", "-t", f"={handle}", "VOX_WORKER_OWNER"
        ).run(check=False)
        if owner.returncode:
            if not owner.stderr.strip().startswith("unknown variable:"):
                TmuxProbe(owner).missing()
            return False
        return owner.stdout.strip() == (
            f"VOX_WORKER_OWNER={records.namespace}:{worker_id}"
        )
