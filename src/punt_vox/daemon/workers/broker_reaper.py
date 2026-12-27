"""Remove private worker brokers whose owning process has exited."""

from __future__ import annotations

import contextlib
import logging
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, final

from punt_vox.core.types.worker_cleanup import CleanupReport
from punt_vox.daemon.workers.environment import WorkerEnvironment
from punt_vox.daemon.workers.startup_probes import StartupProbes

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["BrokerReaper", "BrokerSweep"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BrokerSweep:
    """What one pass over the abandoned brokers did, without any path."""

    failed: tuple[str, ...] = ()
    unprobed: int = 0
    cut_off: bool = False

    def report(self) -> CleanupReport:
        """Name each way the pass fell short of removing every abandoned broker."""
        lines = (
            (self.cut_off, "abandoned broker scan was cut off by the cleanup budget"),
            (
                self.unprobed > 0,
                f"{self.unprobed} abandoned broker owner(s) could not be probed",
            ),
            (bool(self.failed), self._removal_line()),
        )
        return CleanupReport(tuple(text for present, text in lines if present))

    def _removal_line(self) -> str:
        noun = "broker" if len(self.failed) == 1 else "brokers"
        reasons = ", ".join(sorted(set(self.failed)))
        return f"{len(self.failed)} abandoned {noun} could not be removed ({reasons})"


@final
class BrokerReaper:
    """Find abandoned broker directories of one registry namespace."""

    __slots__ = ()

    @classmethod
    def run(cls, namespace: str) -> BrokerSweep:
        """Remove abandoned private brokers, never the harness configuration.

        The pass stops at the startup deadline and says it was cut off. A
        broker whose owner cannot be probed is counted as unprobed, never as
        a failed removal.
        """
        prefix = WorkerEnvironment.broker_prefix(namespace)
        if StartupProbes.expired():
            return BrokerSweep(cut_off=True)
        failed: tuple[str, ...] = ()
        unprobed = 0
        # The directory is read lazily and the deadline asked before each
        # entry, so a budget that runs out never waits for a large listing.
        candidates = cls._candidates(prefix)
        for path in candidates:
            visit = cls._visit(path, prefix)
            failed += visit.failed
            unprobed += visit.unprobed
            if StartupProbes.expired():
                more = next(candidates, None) is not None
                return BrokerSweep(failed, unprobed, cut_off=more)
        return BrokerSweep(failed, unprobed)

    @staticmethod
    def _candidates(prefix: str) -> Iterator[Path]:
        return Path(tempfile.gettempdir()).glob(f"{prefix}*-????????")

    @classmethod
    def _visit(cls, path: Path, prefix: str) -> BrokerSweep:
        owner = path.name.removeprefix(prefix).partition("-")[0]
        try:
            exited = cls._owner_exited(int(owner))
        except ValueError:
            return BrokerSweep()
        except OSError as exc:
            logger.warning(
                "Worker broker %s owner not probed (%s)", path.name, type(exc).__name__
            )
            return BrokerSweep(unprobed=1)
        if not exited:
            return BrokerSweep()
        try:
            cls._remove_broker(path)
        except OSError as exc:
            logger.warning(
                "Worker broker %s not removed (%s)", path.name, type(exc).__name__
            )
            return BrokerSweep(failed=(type(exc).__name__,))
        return BrokerSweep()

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
