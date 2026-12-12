"""Doctor sub-check for the per-repo deposited guide against the packaged asset.

The deposited guide (``.punt-labs/vox/CLAUDE.md``) is @-imported by the repo's
own ``CLAUDE.md``, so it is what every agent working in the repo actually
reads. Nothing else surfaces whether it has fallen behind the packaged source;
a stale copy silently teaches agents tools that have been retired.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Literal, Self, final

from punt_vox.dirs import find_repo_root
from punt_vox.doctor_guide_row import DepositedGuide, Freshness
from punt_vox.doctor_import_line import ImportLineCheck
from punt_vox.doctor_result import CheckResult
from punt_vox.enablement import RepoEnablement
from punt_vox.enablement_state import EffectiveEnablement, EnablementState
from punt_vox.guide_stamp import GuideStamp, GuideStampVerdict
from punt_vox.path_kind import PathKind
from punt_vox.refresh_blocker import BlockerReason, RefreshBlocker

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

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


@final
class GuideCheck:
    """Verdict for the deposited guide and the import line that loads it.

    The guide is up to date, unstamped, out of date, or missing; wherever a
    guide loads, the host file must also carry its ``@``-import line.

    Stateless past the imports, like :class:`~punt_vox.doctor_mpv.MpvCheck`:
    the repo root and the packaged asset are located afresh on every run.
    """

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create a guide check."""
        return super().__new__(cls)

    def run(self) -> list[CheckResult]:
        """Return enablement and guide rows, or no rows outside a repository."""
        root = find_repo_root()
        if root is None:
            return []
        state = EnablementState.resolve(root)
        results: list[CheckResult] = [self._enablement_result(state)]
        results.extend(self._unreadable_marker_rows(root))
        scopes = EnablementState.audited_scopes(root)
        if not scopes:
            results.extend(self._dormant_results(root))
        for scope in scopes:
            results.extend(self._scope_results(root, scope, tagged=len(scopes) > 1))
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

    @staticmethod
    def _scope_results(root: Path, scope: _Scope, *, tagged: bool) -> list[CheckResult]:
        """Return the guide and import-line rows for an enabled *scope*.

        A refresh hint goes on a row only where the refresh would go through;
        otherwise the row names what stops it. A personal scope beside the
        project scope has no command that repairs it, so it only warns.
        """
        enablement = RepoEnablement.for_repo(root, scope=scope)
        blocker = enablement.refresh_blocker()
        by_hand = (
            blocker is not None and blocker.reason is BlockerReason.MANAGED_IN_PROJECT
        )
        label = f" ({scope})" if tagged else ""
        remedy = _remedy(scope, blocker)
        return [
            DepositedGuide(
                _GUIDES[scope](root),
                f"deposited guide{label}",
                remedy,
                _packaged,
                strict=not by_hand,
            ).run(),
            ImportLineCheck(
                enablement, label, remedy, blocker, strict=not by_hand
            ).run(),
        ]

    @staticmethod
    def _dormant_results(root: Path) -> list[CheckResult]:
        """Return rows for deposits found where no scope is enabled.

        They are informational: nothing loads them, and a disable keeps them on
        purpose. Each row names its scope when both exist.
        """
        guides: dict[_Scope, Path] = {}
        for scope, locate in _GUIDES.items():
            if _may_exist(locate(root)):
                guides[scope] = locate(root)
        rows: list[CheckResult] = []
        for scope, guide in guides.items():
            blocker = RepoEnablement.for_repo(root, scope=scope).refresh_blocker()
            name = (
                f"deposited guide ({scope})" if len(guides) > 1 else "deposited guide"
            )
            rows.append(
                DepositedGuide(
                    guide, name, _remedy(scope, blocker), _packaged, strict=False
                ).run()
            )
        return rows

    @staticmethod
    def _enablement_result(state: EffectiveEnablement) -> CheckResult:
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


def _remedy(scope: _Scope, blocker: RefreshBlocker | None) -> str:
    """Return the refresh hint for *scope*, or what stops the refresh.

    A broken install comes first: a refresh deposits the packaged guide, so it
    cannot repair anything until the package is reinstalled.
    """
    try:
        _packaged()
    except (OSError, UnicodeDecodeError):
        return _REINSTALL
    return _REMEDIES[scope] if blocker is None else f" — {blocker}"


def _packaged() -> Callable[[Path], Freshness]:
    """Open the packaged guide and return how to compare a deposit with it.

    Raises:
        OSError: The packaged guide cannot be read.
        UnicodeDecodeError: The packaged guide is not valid UTF-8, so a refresh
            could not deposit it either.
    """
    stamp = GuideStamp.for_packaged_asset()
    stamp.stamped()
    return partial(_compare, stamp)


def _compare(stamp: GuideStamp, path: Path) -> Freshness:
    """Compare the guide at *path* with the packaged asset *stamp* hashes."""
    verdict = stamp.verify(path)
    if verdict is GuideStampVerdict.AGREE:
        return Freshness.AGREE
    if verdict is GuideStampVerdict.DIVERGE:
        return Freshness.DIVERGE
    return Freshness.UNSTAMPED


def _may_exist(guide: Path) -> bool:
    """Return whether *guide* is there, or cannot be told not to be."""
    try:
        return PathKind.of(guide) is not PathKind.ABSENT
    except OSError:
        return True
