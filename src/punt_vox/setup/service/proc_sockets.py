"""Linux listener ownership read from ``/proc``, one deadline for the whole scan."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.setup.service.backend import PortProbeError

if TYPE_CHECKING:
    from punt_vox.setup.service.deadline import Deadline
    from punt_vox.setup.service.listen_address import ListenAddress


@final
class ProcSockets:
    """Match a process's socket inodes against the LISTEN rows of the kernel tables.

    Asked of one process, so it never walks every open file on the host. The
    deadline is checked before each table is read and before each fd: a
    process with thousands of open files cannot carry the scan past it.
    """

    __slots__ = ("_deadline", "_step_s")

    _PROC: ClassVar[Path] = Path("/proc")
    # /proc/net/tcp: the state column reads 0A for a LISTEN socket.
    _LISTEN: ClassVar[str] = "0A"
    # Raised as a PortProbeError once the deadline passes mid-scan.
    _LATE: ClassVar[str] = "holder check ran out of time"

    _deadline: Deadline
    _step_s: float

    def __new__(cls, deadline: Deadline, step_s: float) -> Self:
        """Bind the deadline and the most one step may take of what it leaves."""
        self = super().__new__(cls)
        self._deadline = deadline
        self._step_s = step_s
        return self

    def holds(self, pid: int, address: ListenAddress) -> bool:
        """Return True when *pid* holds a LISTEN socket at *address*.

        Raises:
            PortProbeError: If a table or the process's fd directory cannot be
                read, a table row cannot be parsed, or the deadline passes.
        """
        listening = self._listening_sockets(address)
        fd_dir = self._PROC / str(pid) / "fd"
        links: set[str] = set()
        try:
            for entry in fd_dir.iterdir():
                self._deadline.cap(self._step_s, self._LATE)
                links.add(self._link(entry))
        except OSError as exc:
            msg = f"cannot read {fd_dir}: {exc}"
            raise PortProbeError(msg) from exc
        return not listening.isdisjoint(links)

    @staticmethod
    def _link(entry: Path) -> str:
        """Return what the fd symlink *entry* points at; ``""`` once it is closed."""
        try:
            return str(entry.readlink())
        except FileNotFoundError:
            return ""

    def _listening_sockets(self, address: ListenAddress) -> frozenset[str]:
        """Return the ``socket:[inode]`` links of every LISTEN socket at *address*."""
        found: set[str] = set()
        for table in ("tcp", "tcp6"):
            self._deadline.cap(self._step_s, self._LATE)
            path = self._PROC / "net" / table
            try:
                rows = path.read_text(encoding="ascii").splitlines()[1:]
            except FileNotFoundError:
                continue  # no IPv6 on this host
            except (OSError, UnicodeDecodeError) as exc:
                msg = f"cannot read {path}: {exc}"
                raise PortProbeError(msg) from exc
            forms = address.proc_forms(table)
            try:
                found.update(self._listen_link(row, forms) for row in rows)
            except ValueError as exc:
                raise PortProbeError(f"cannot parse {path} {exc}") from exc
        found.discard("")
        return frozenset(found)

    @classmethod
    def _listen_link(cls, row: str, forms: frozenset[str]) -> str:
        """Return one table *row*'s socket link if it listens at one of *forms*.

        Raises:
            ValueError: If the row is not in the kernel's table format.
        """
        fields = row.split()
        # local_address is HEXIP:HEXPORT; st is the state; inode is the 10th field.
        try:
            listens = fields[3] == cls._LISTEN
            local = fields[1]
            ip_hex, port_hex = local.rsplit(":", 1)
            well_formed = int(ip_hex, 16) >= 0 and int(port_hex, 16) >= 0
            inode = fields[9]
        except (IndexError, ValueError) as exc:
            msg = f"row {row.strip()[:24]!r}: {exc}"
            raise ValueError(msg) from exc
        if not (well_formed and listens) or local not in forms:
            return ""
        return f"socket:[{inode}]"
