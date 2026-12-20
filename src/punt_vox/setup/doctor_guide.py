"""Doctor sub-check for the per-repo deposited guide against the packaged asset.

The deposited guide (``.punt-labs/vox/CLAUDE.md``) is @-imported by the repo's
own ``CLAUDE.md``, so it is what every agent working in the repo actually
reads. Nothing else surfaces whether it has fallen behind the packaged source;
a stale copy silently teaches agents tools that have been retired.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol, Self, final

from punt_vox.setup.doctor_guide_row import DepositedGuide
from punt_vox.setup.doctor_import_line import ImportLineCheck
from punt_vox.setup.doctor_result import CheckResult
from punt_vox.setup.path_kind import PathKind
from punt_vox.setup.refresh_blocker import BlockerReason, RefreshBlocker

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from punt_vox.setup.doctor_guide_row import Freshness
    from punt_vox.setup.enablement import RepoEnablement
    from punt_vox.setup.enablement_reading import EnablementReading

    # Opens the packaged guide and returns how to compare a deposit with it;
    # raises OSError or UnicodeDecodeError when the install is broken.
    type PackagedGuide = Callable[[], Callable[[Path], Freshness]]

__all__ = ["GuideCheck"]

type _Scope = Literal["project", "local"]

# Each scope's own refresh command; an unscoped ``vox enable`` selects local.
_REMEDIES: Mapping[_Scope, str] = {
    "project": " — run 'vox enable --scope project --refresh' to refresh",
    "local": " — run 'vox enable --refresh' to refresh",
}
_REINSTALL = " — reinstall punt-vox"
_GUIDES: Mapping[_Scope, Callable[[Path], Path]] = {
    "project": lambda root: root / ".punt-labs" / "vox" / "CLAUDE.md",
    "local": lambda root: root / ".punt-labs" / "local" / "vox" / "CLAUDE.md",
}
_MARKERS: tuple[tuple[str, ...], ...] = (
    (".punt-labs", "vox", "opt-out"),
    (".punt-labs", "vox", "enabled"),
    (".punt-labs", "local", "vox", "disabled"),
    (".punt-labs", "local", "vox", "enabled"),
)


class _Repository(Protocol):
    """The repository under check: its top directory and each scope's machine."""

    @property
    def root(self) -> Path:
        """Return the repository's top directory."""
        ...

    def scoped(self, scope: _Scope) -> RepoEnablement:
        """Return the enablement machine bound to *scope*'s files."""
        ...


@final
class GuideCheck:
    """Verdict for the deposited guide and the import line that loads it.

    The guide is up to date, unstamped, out of date, or missing; wherever a
    guide loads, the host file must also carry its ``@``-import line.

    The caller locates the repository and reads its enablement state; the
    check judges what it is given, so it opens no marker of its own.
    """

    __slots__ = ("_packaged", "_repo", "_root", "_scopes", "_state")

    _repo: _Repository
    _root: Path
    _state: EnablementReading
    _scopes: tuple[_Scope, ...]
    _packaged: PackagedGuide

    def __new__(
        cls,
        repo: _Repository,
        state: EnablementReading,
        scopes: tuple[_Scope, ...],
        packaged: PackagedGuide,
    ) -> Self:
        """Check the guides of *repo*, enabled in *scopes*."""
        self = super().__new__(cls)
        self._repo = repo
        self._root = repo.root
        self._state = state
        self._scopes = scopes
        self._packaged = packaged
        return self

    def run(self) -> list[CheckResult]:
        """Return the enablement row, then the guide and import-line rows."""
        results: list[CheckResult] = [self._enablement_result(self._state)]
        results.extend(self._unreadable_marker_rows(self._root))
        if not self._scopes:
            results.extend(self._dormant_results())
        tagged = len(self._scopes) > 1
        for scope in self._scopes:
            results.extend(self._scope_results(scope, tagged=tagged))
        return results

    @staticmethod
    def _unreadable_marker_rows(root: Path) -> list[CheckResult]:
        """Return a warning for each marker whose state could not be read.

        Enablement resolution reads an unreadable marker as absent, which would
        report a repository vox is enabled in as off.
        """
        reasons: dict[str, None] = {}
        for parts in _MARKERS:
            try:
                PathKind.of(root.joinpath(*parts))
            except OSError as exc:
                reasons[(exc.strerror or type(exc).__name__).lower()] = None
        return [
            CheckResult.warn(f"enablement marker unreadable ({r})") for r in reasons
        ]

    def _scope_results(self, scope: _Scope, *, tagged: bool) -> list[CheckResult]:
        """Return the guide and import-line rows for an enabled *scope*.

        A refresh hint goes on a row only where the refresh would go through;
        otherwise the row names what stops it. A personal scope beside the
        project scope has no command that repairs it, so it only warns.
        """
        enablement = self._repo.scoped(scope)
        blocker = enablement.refresh_blocker()
        by_hand = (
            blocker is not None and blocker.reason is BlockerReason.MANAGED_IN_PROJECT
        )
        label = f" ({scope})" if tagged else ""
        remedy = self._remedy(scope, blocker, self._packaged)
        return [
            DepositedGuide(
                _GUIDES[scope](self._root),
                f"deposited guide{label}",
                remedy,
                self._packaged,
                strict=not by_hand,
            ).run(),
            ImportLineCheck(
                enablement, label, remedy, blocker, strict=not by_hand
            ).run(),
        ]

    def _dormant_results(self) -> list[CheckResult]:
        """Return rows for deposits found where no scope is enabled.

        They are informational: nothing loads them, and a disable keeps them on
        purpose. Each row names its scope when both exist.
        """
        guides: dict[_Scope, Path] = {}
        for scope, locate in _GUIDES.items():
            if _may_exist(locate(self._root)):
                guides[scope] = locate(self._root)
        rows: list[CheckResult] = []
        for scope, guide in guides.items():
            enablement = self._repo.scoped(scope)
            blocker = enablement.refresh_blocker()
            name = (
                f"deposited guide ({scope})" if len(guides) > 1 else "deposited guide"
            )
            rows.append(
                DepositedGuide(
                    guide,
                    name,
                    self._remedy(scope, blocker, self._packaged),
                    self._packaged,
                    strict=False,
                ).run()
            )
        return rows

    @staticmethod
    def _enablement_result(state: EnablementReading) -> CheckResult:
        """Report the effective enablement state and deciding file (TED-24)."""
        on_off = "on" if state.on else "off"
        detail = (
            f"{state.status} ({state.deciding_file})"
            if state.deciding_file is not None
            else state.status
        )
        if state.shared_guide_loads and not state.on:
            detail += "; shared guide still loads"
        return CheckResult.ok(f"enablement: {on_off} — {detail}")

    @staticmethod
    def _remedy(
        scope: _Scope, blocker: RefreshBlocker | None, packaged: PackagedGuide
    ) -> str:
        """Return the refresh hint for *scope*, or what stops the refresh.

        A broken install comes first: a refresh deposits the packaged guide, so
        it cannot repair anything until the package is reinstalled.
        """
        try:
            packaged()
        except (OSError, UnicodeDecodeError):
            return _REINSTALL
        return _REMEDIES[scope] if blocker is None else f" — {blocker}"


def _may_exist(guide: Path) -> bool:
    """Return whether *guide* is there, or cannot be told not to be."""
    try:
        return PathKind.of(guide) is not PathKind.ABSENT
    except OSError:
        return True
