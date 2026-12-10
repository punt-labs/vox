"""Doctor row for the ``@``-import line that loads a scope's deposited guide.

Enablement registers one bare import line in the host file (``CLAUDE.md`` for
the shared scope, ``CLAUDE.local.md`` for the personal one). Without it the
deposited guide never loads, and ``vox enable --refresh`` repairs only the
cases where the line is absent: a host that cannot be read, or that carries
the line twice, is named for what it is and never advised a refresh.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.doctor_result import CheckResult

if TYPE_CHECKING:
    from pathlib import Path


__all__ = ["ImportLineCheck"]


class ImportHost(Protocol):
    """The host-file import a check reads: its path, line, and top-level count."""

    @property
    def path(self) -> Path:
        """Return the host file path."""
        ...

    @property
    def import_line(self) -> str:
        """Return the canonical import line the host should carry."""
        ...

    def occurrences(self) -> int:
        """Return the top-level copies of the line in the host."""
        ...

    def refuse_unregistrable(self) -> None:
        """Raise ``ValueError`` when a refresh would refuse the host."""
        ...


_FIX_READ = "fix the file's permissions or encoding"


@final
class ImportLineCheck:
    """Verdict for one scope's import line in its host file."""

    __slots__ = ("_label", "_remedy", "_writer")

    _writer: ImportHost
    _label: str
    _remedy: str

    def __new__(cls, writer: ImportHost, label: str, remedy: str) -> Self:
        """Bind the scope's import *writer*, its row *label*, and *remedy* text."""
        self = super().__new__(cls)
        self._writer = writer
        self._label = label
        self._remedy = remedy
        return self

    def run(self) -> CheckResult:
        """Return present, lacking, duplicated, or unreadable for the host file."""
        problem = self._host_problem(self._writer.path)
        if problem is not None:
            return self._warn(f"{self._writer.path.name} {problem}")
        try:
            count = self._count()
        except (OSError, ValueError) as exc:
            return self._warn(self._read_failure(exc))
        return self._by_count(count)

    def _count(self) -> int:
        """Return the top-level copies of the line; raise if a refresh would refuse.

        A host ending inside a code fence that never closes is refused by a
        refresh too, so the refusal is surfaced here rather than advised away.
        """
        count = self._writer.occurrences()
        if count == 0:
            self._writer.refuse_unregistrable()
        return count

    def _by_count(self, count: int) -> CheckResult:
        host, line = self._writer.path.name, self._writer.import_line
        if count == 0:
            return CheckResult.warn(f"{self._name}: {host} lacks {line}{self._remedy}")
        if count > 1:
            return self._warn(
                f"{host} carries {line} {count} times"
                f" — remove all but one copy of {line}"
            )
        return CheckResult.ok(f"{self._name}: present in {host}")

    @property
    def _name(self) -> str:
        return f"import line{self._label}"

    def _warn(self, detail: str) -> CheckResult:
        return CheckResult.warn(f"{self._name}: {detail}")

    @staticmethod
    def _host_problem(host: Path) -> str | None:
        """Describe why *host* is not a file a refresh could write, or ``None``."""
        try:
            if host.is_symlink() and not host.exists():
                return "is a dangling symlink"
            if host.exists() and not host.is_file():
                return "is not a regular file"
        except OSError as exc:
            return f"is unreachable ({exc.strerror or type(exc).__name__})".lower()
        return None

    def _read_failure(self, exc: OSError | ValueError) -> str:
        """Name why the host could not be read, in the exception's own terms."""
        host = self._writer.path.name
        if isinstance(exc, OSError):
            reason = (exc.strerror or "").lower()
            return f"{host} unreadable ({type(exc).__name__}: {reason}) — {_FIX_READ}"
        if isinstance(exc, UnicodeDecodeError):
            return f"{host} unreadable ({type(exc).__name__}) — {_FIX_READ}"
        return str(exc)
