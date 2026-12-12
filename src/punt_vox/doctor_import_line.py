"""Doctor row for the ``@``-import line that loads a scope's deposited guide.

Enablement registers one bare import line in the host file (``CLAUDE.md`` for
the shared scope, ``CLAUDE.local.md`` for the personal one). Without it the
deposited guide never loads, and ``vox enable --refresh`` repairs only the
cases where the line is absent: a host that cannot be read, that a refresh
would refuse, or that carries the line twice, is named for what it is and
never advised a refresh.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.doctor_result import CheckResult

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.enablement import RepoEnablement

__all__ = ["ImportLineCheck"]

_FIX_READ = "fix the file's permissions or encoding"


@final
class ImportLineCheck:
    """Verdict for one scope's import line in its host file."""

    __slots__ = ("_enablement", "_label", "_remedy")

    _enablement: RepoEnablement
    _label: str
    _remedy: str

    # A refusal names the host by its path, or the file it links to as a quoted
    # one; rows carry the host's name and never a path.
    _QUOTED_PATH: ClassVar[re.Pattern[str]] = re.compile(r"'/[^']*'")

    def __new__(cls, enablement: RepoEnablement, label: str, remedy: str) -> Self:
        """Bind the scope's *enablement*, its row *label*, and *remedy* text."""
        self = super().__new__(cls)
        self._enablement = enablement
        self._label = label
        self._remedy = remedy
        return self

    def run(self) -> CheckResult:
        """Return present, lacking, duplicated, or unreadable for the host file."""
        writer = self._enablement.import_writer
        problem = self._host_problem(writer.path)
        if problem is not None:
            return self._warn(f"{writer.path.name} {problem}")
        try:
            count = self._enablement.audit_import()
        except (OSError, ValueError) as exc:
            return self._warn(self._read_failure(exc))
        return self._by_count(count)

    def _by_count(self, count: int) -> CheckResult:
        writer = self._enablement.import_writer
        host, line = writer.path.name, writer.import_line
        if count == 0:
            # Missing means the guide never loads: a failure, not a caution.
            return CheckResult.fail(f"{self._name}: {host} lacks {line}{self._remedy}")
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
        """Name why the host could not be read or would be refused, in its terms."""
        host = self._enablement.import_writer.path.name
        if isinstance(exc, OSError):
            reason = (exc.strerror or "").lower()
            return f"{host} unreadable ({type(exc).__name__}: {reason}) — {_FIX_READ}"
        if isinstance(exc, UnicodeDecodeError):
            return f"{host} unreadable ({type(exc).__name__}) — {_FIX_READ}"
        path = self._enablement.import_writer.path
        message = str(exc).replace(str(path), path.name)
        return self._QUOTED_PATH.sub("'<path>'", message)
