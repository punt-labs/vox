"""Remove private worker brokers whose owning process has exited."""

from __future__ import annotations

import contextlib
import logging
import os
import stat
import tempfile
from pathlib import Path
from typing import final

from punt_vox.voxd.workers.broker_sweep import BrokerSweep
from punt_vox.voxd.workers.environment import WorkerEnvironment
from punt_vox.voxd.workers.startup_probes import StartupProbes

logger = logging.getLogger(__name__)


@final
class BrokerReaper:
    """Find abandoned broker directories of one registry namespace."""

    __slots__ = ()

    @classmethod
    def run(cls, namespace: str) -> BrokerSweep:
        """Remove abandoned private brokers, never the harness configuration.

        The pass stops at the startup deadline; the brokers it did not reach
        count as unchecked. A broker whose owner cannot be probed is
        unchecked too, never a failed removal.
        """
        prefix = WorkerEnvironment.broker_prefix(namespace)
        paths = sorted(Path(tempfile.gettempdir()).glob(f"{prefix}*-????????"))
        failed: tuple[str, ...] = ()
        unchecked = 0
        for index, path in enumerate(paths):
            if StartupProbes.expired():
                unchecked += len(paths) - index
                break
            visit = cls._visit(path, prefix)
            failed += visit.failed
            unchecked += visit.unchecked
        return BrokerSweep(failed, unchecked, len(paths))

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
            return BrokerSweep(unchecked=1)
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
