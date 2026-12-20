"""Whether systemd counts a process in the installed ``voxd.service`` cgroup.

systemd puts every process the system unit vox installs in
``/system.slice/voxd.service`` (or a child of it). A user-scope
``voxd.service`` lives under ``user.slice`` and is not the installed service.
macOS has no ``/proc`` and launchd keeps no cgroup, so there the answer is
always "not counted".
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Self, final

from punt_vox.setup.service.backend import PortProbeError

__all__ = ["ServiceCgroup"]


@final
class ServiceCgroup:
    """One process's cgroup file, ``/proc/<pid>/cgroup``."""

    __slots__ = ("_file",)

    _PROC: ClassVar[Path] = Path("/proc")
    _UNIT: ClassVar[str] = "/system.slice/voxd.service"

    _file: Path

    def __new__(cls, pid: int) -> Self:
        """Point at the cgroup file of *pid*."""
        self = super().__new__(cls)
        self._file = cls._PROC / str(pid) / "cgroup"
        return self

    def counts(self) -> bool:
        """Return True when systemd counts the process in voxd.service's cgroup.

        ``False`` when the process is gone or the host has no ``/proc``.
        Any other read failure raises.

        Raises:
            PortProbeError: If the cgroup file is there but cannot be read.
        """
        try:
            text = self._file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return False
        except OSError as exc:
            msg = f"cannot read {self._file}: {exc}"
            raise PortProbeError(msg) from exc
        return any(self._in_unit(line) for line in text.splitlines())

    @classmethod
    def _in_unit(cls, line: str) -> bool:
        """Return True when one ``/proc/<pid>/cgroup`` line names the unit.

        The path is the field after the last ``:`` (cgroup v1 lines carry a
        controller list before it).
        """
        path = line.rsplit(":", 1)[-1].strip()
        return path == cls._UNIT or path.startswith(cls._UNIT + "/")
