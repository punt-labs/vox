"""Doctor row for one deposited guide file: present, fresh, readable, or in the way."""

from __future__ import annotations

from enum import Enum, unique
from typing import TYPE_CHECKING, Self, final

from punt_vox.setup.doctor_result import CheckResult
from punt_vox.setup.path_kind import PathKind

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ["DepositedGuide", "Freshness"]


def _reason(exc: OSError | UnicodeDecodeError) -> str:
    """Return why a read failed, without the path the exception carries."""
    if isinstance(exc, UnicodeDecodeError):
        return "not valid utf-8"
    return (exc.strerror or type(exc).__name__).lower()


@unique
class Freshness(Enum):
    """How a deposited guide compares with the packaged asset."""

    AGREE = "agree"
    DIVERGE = "diverge"
    UNSTAMPED = "unstamped"


@final
class DepositedGuide:
    """Verdict for one deposited guide file.

    *strict* is whether a guide that is missing or out of date fails the check
    or only warns: it fails where an enabled scope loads the guide, and warns
    for a copy nothing loads or one no command can repair.
    """

    __slots__ = ("_name", "_path", "_remedy", "_source", "_strict")

    _path: Path
    _name: str
    _remedy: str
    _strict: bool
    _source: Callable[[], Callable[[Path], Freshness]]

    def __new__(
        cls,
        path: Path,
        name: str,
        remedy: str,
        source: Callable[[], Callable[[Path], Freshness]],
        *,
        strict: bool,
    ) -> Self:
        """Bind the guide *path*, its row *name*, *remedy*, *source*, and *strict*.

        *source* opens the packaged guide and returns how to compare a deposit
        with it; it raises ``OSError`` or ``UnicodeDecodeError`` where the
        packaged guide cannot be read or decoded.
        """
        self = super().__new__(cls)
        self._path = path
        self._name = name
        self._remedy = remedy
        self._strict = strict
        self._source = source
        return self

    def run(self) -> CheckResult:
        """Return the row for the guide at the path, whatever stands there."""
        try:
            compare = self._source()
        except (OSError, UnicodeDecodeError) as exc:
            # ``str(exc)`` carries the asset's install path; doctor rows report
            # verdicts, never host locations, so only ``strerror`` is kept. A
            # refresh cannot recreate a guide from an asset that is not there.
            return CheckResult.fail(
                f"{self._name}: packaged asset unreadable ({_reason(exc)})"
                " — reinstall punt-vox"
            )
        try:
            kind = PathKind.of(self._path)
        except OSError as exc:
            # Not absent: a refresh cannot repair a path that cannot be reached.
            return CheckResult.warn(f"{self._name}: unreadable ({_reason(exc)})")
        if kind is PathKind.FILE:
            return self._freshness(compare)
        if kind is PathKind.ABSENT:
            return self._unmet(f"missing{self._remedy}")
        return self._unmet(
            f"{self._path.name} is a {kind.value} — move or remove it"
            if kind is not PathKind.OTHER
            else f"{self._path.name} is not a regular file — move or remove it"
        )

    def _unmet(self, detail: str) -> CheckResult:
        """Return a failure where the guide must be there, a warning elsewhere."""
        message = f"{self._name}: {detail}"
        return CheckResult.fail(message) if self._strict else CheckResult.warn(message)

    def _freshness(self, compare: Callable[[Path], Freshness]) -> CheckResult:
        """Return up to date, out of date, unstamped, or an unreadable-file row."""
        try:
            self._path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            # A refresh replaces the file without reading it.
            return CheckResult.warn(f"{self._name}: not valid utf-8{self._remedy}")
        except OSError as exc:
            return CheckResult.warn(f"{self._name}: unreadable ({_reason(exc)})")
        verdict = compare(self._path)
        if verdict is Freshness.AGREE:
            return CheckResult.ok(f"{self._name}: up to date")
        if verdict is Freshness.DIVERGE:
            return self._unmet(f"out of date{self._remedy}")
        return CheckResult.warn(
            f"{self._name}: unstamped, freshness unknown{self._remedy}"
        )
