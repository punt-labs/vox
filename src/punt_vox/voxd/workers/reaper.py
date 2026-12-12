"""Clean only positively identified artifacts owned by this worker registry."""

from __future__ import annotations

import contextlib
import enum
import logging
import os
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, final
from uuid import UUID

from punt_vox.types_worker_cleanup import CleanupReport
from punt_vox.voxd.workers.command import WorkerCommand
from punt_vox.voxd.workers.environment import WorkerEnvironment
from punt_vox.voxd.workers.startup_probes import StartupProbes
from punt_vox.voxd.workers.tmux_probe import TmuxProbe

if TYPE_CHECKING:
    from punt_vox.voxd.workers.records import WorkerRecords
    from punt_vox.voxd.workers.tmux import TmuxWorkerProvider

logger = logging.getLogger(__name__)


class _Reaped(enum.Enum):
    """How far one tmux session got through cleanup."""

    CHECKED = "checked"
    UNVERIFIED = "unverified"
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
            cls.reap_brokers(records.namespace)
        except OSError as exc:
            logger.warning("Worker broker reaper unavailable (%s)", type(exc).__name__)
            return report.and_then(
                CleanupReport((f"broker cleanup did not run ({type(exc).__name__})",))
            )
        return report

    @classmethod
    def reap_brokers(cls, namespace: str) -> None:
        """Remove abandoned private brokers, never the harness configuration."""
        prefix = WorkerEnvironment.broker_prefix(namespace)
        for path in Path(tempfile.gettempdir()).glob(f"{prefix}*-????????"):
            owner = path.name.removeprefix(prefix).partition("-")[0]
            with contextlib.suppress(OSError, ValueError):
                if not cls._owner_exited(int(owner)):
                    continue
                cls._remove_broker(path)

    @staticmethod
    def _owner_exited(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    @staticmethod
    def _remove_broker(path: Path) -> None:
        info = path.lstat()
        if info.st_uid != os.getuid() or info.st_mode != stat.S_IFDIR | 0o700:
            return
        address = path / "socket"
        with contextlib.suppress(FileNotFoundError):
            if stat.S_ISSOCK(address.lstat().st_mode):
                address.unlink()
        path.rmdir()

    @classmethod
    def _sessions(
        cls, records: WorkerRecords, provider: TmuxWorkerProvider
    ) -> CleanupReport:
        listed = WorkerCommand("list-sessions", "-F", "#{session_name}").run(
            check=False
        )
        if listed.returncode and not cls._server_absent(listed):
            logger.warning("Worker session reaper: tmux list-sessions failed")
            return CleanupReport(
                (f"tmux list-sessions failed (rc={listed.returncode})",)
            )
        handles = listed.stdout.splitlines()
        outcomes = StartupProbes.completed(
            handles, lambda handle: cls._reap_session(records, provider, handle)
        )
        unchecked = (len(handles) - len(outcomes)) + outcomes.count(_Reaped.UNVERIFIED)
        problems: list[str] = []
        if unchecked:
            problems.append(
                f"{unchecked} of {len(handles)} tmux sessions were not checked "
                "(budget ran out or tmux did not answer)"
            )
        if unstopped := outcomes.count(_Reaped.STOP_FAILED):
            problems.append(f"{unstopped} orphan sessions could not be stopped")
        return CleanupReport(tuple(problems))

    @staticmethod
    def _server_absent(result: subprocess.CompletedProcess[str]) -> bool:
        """Return whether a failed tmux command only found no server or session."""
        try:
            return TmuxProbe.missing(result)
        except RuntimeError:
            return False

    @classmethod
    def _reap_session(
        cls, records: WorkerRecords, provider: TmuxWorkerProvider, handle: str
    ) -> _Reaped:
        """Check *handle* and stop it if it is this registry's orphan.

        Any failure for one handle is contained here, so the remaining
        handles and the broker cleanup still run.
        """
        try:
            orphan = cls._orphan(records, handle)
        except Exception:
            logger.exception("Worker session %s could not be checked", handle)
            return _Reaped.UNVERIFIED
        if not orphan:
            return _Reaped.CHECKED
        try:
            provider.stop(handle)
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
                TmuxProbe.missing(owner)
            return False
        return owner.stdout.strip() == (
            f"VOX_WORKER_OWNER={records.namespace}:{worker_id}"
        )
