"""Doctor row for the ``@``-import line that loads a scope's deposited guide.

Enablement registers one bare import line in the host file (``CLAUDE.md`` for
the shared scope, ``CLAUDE.local.md`` for the personal one). Without it the
deposited guide never loads, and ``vox enable --refresh`` repairs only the
cases where the line is absent: a host that cannot be read, that a refresh
would refuse, or that carries the line twice, is named for what it is and
never advised a refresh. Each row is built from what was found, never from a
refusal's own text, which names paths.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.doctor_result import CheckResult
from punt_vox.path_kind import PathKind

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.enablement import RepoEnablement

__all__ = ["ImportLineCheck"]

_FIX_READ = "fix the file's permissions or encoding"


@final
class ImportLineCheck:
    """Verdict for one scope's import line in its host file.

    *strict* is whether a missing line fails the check or only warns: it fails
    where an enabled scope loads the guide, and warns where no command can add
    the line.
    """

    __slots__ = ("_enablement", "_label", "_remedy", "_strict")

    _enablement: RepoEnablement
    _label: str
    _remedy: str
    _strict: bool

    def __new__(
        cls, enablement: RepoEnablement, label: str, remedy: str, *, strict: bool
    ) -> Self:
        """Bind the scope's *enablement*, its row *label*, *remedy*, and *strict*."""
        self = super().__new__(cls)
        self._enablement = enablement
        self._label = label
        self._remedy = remedy
        self._strict = strict
        return self

    def run(self) -> CheckResult:
        """Return present, lacking, duplicated, or unreadable for the host file."""
        host = self._enablement.import_writer.path
        problem = self._host_problem(host)
        if problem is not None:
            return self._warn(f"{host.name} {problem}")
        try:
            self._enablement.refuse_host_link()
        except ValueError:
            return self._warn(self._link_refusal(host))
        try:
            count = self._enablement.import_writer.audit()
        except UnicodeDecodeError:
            return self._warn(
                f"{host.name} unreadable (UnicodeDecodeError) — {_FIX_READ}"
            )
        except OSError as exc:
            reason = (exc.strerror or "").lower()
            return self._warn(
                f"{host.name} unreadable ({type(exc).__name__}: {reason}) — {_FIX_READ}"
            )
        except ValueError:
            return self._warn(
                f"{host.name} ends inside an unclosed code fence; close it first"
            )
        return self._by_count(count)

    def _by_count(self, count: int) -> CheckResult:
        writer = self._enablement.import_writer
        host, line = writer.path.name, writer.import_line
        if count == 0:
            message = f"{self._name}: {host} lacks {line}{self._remedy}"
            # Missing means the guide never loads: a failure where a command fixes it.
            return (
                CheckResult.fail(message) if self._strict else CheckResult.warn(message)
            )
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
    def _link_refusal(host: Path) -> str:
        """Describe why a refresh would not write *host*, without naming a path."""
        if host.is_symlink():
            return (
                f"{host.name} is a symlink a refresh would refuse to write through"
                " — replace it with a regular file"
            )
        return f"{host.name} cannot be written by a refresh"

    @staticmethod
    def _host_problem(host: Path) -> str | None:
        """Describe why *host* is not a file a refresh could write, or ``None``.

        A link to a file that does not exist yet is not a problem: whether a
        refresh may create it is decided by the link checks.
        """
        try:
            kind = PathKind.of(host)
        except OSError as exc:
            return f"is unreachable ({exc.strerror or type(exc).__name__})".lower()
        if kind in {PathKind.DIRECTORY, PathKind.OTHER}:
            return "is not a regular file"
        return None
