"""Remove private worker brokers whose owning process has exited."""

from __future__ import annotations

import contextlib
import logging
import os
import stat
import tempfile
from pathlib import Path
from typing import final

from punt_vox.voxd.workers.environment import WorkerEnvironment

logger = logging.getLogger(__name__)


@final
class BrokerReaper:
    """Find abandoned broker directories of one registry namespace."""

    __slots__ = ()

    @classmethod
    def run(cls, namespace: str) -> tuple[str, ...]:
        """Remove abandoned private brokers, never the harness configuration.

        Return the exception type name of each removal that failed; paths
        stay out of the result because it reaches clients.
        """
        prefix = WorkerEnvironment.broker_prefix(namespace)
        failures: list[str] = []
        for path in Path(tempfile.gettempdir()).glob(f"{prefix}*-????????"):
            owner = path.name.removeprefix(prefix).partition("-")[0]
            try:
                if not cls._owner_exited(int(owner)):
                    continue
                cls._remove_broker(path)
            except ValueError:
                continue
            except OSError as exc:
                logger.warning(
                    "Worker broker %s not removed (%s)", path.name, type(exc).__name__
                )
                failures.append(type(exc).__name__)
        return tuple(failures)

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
