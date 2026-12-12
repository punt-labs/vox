"""Doctor sub-check for the per-repo deposited guide against the packaged asset.

The deposited guide (``.punt-labs/vox/CLAUDE.md``) is @-imported by the repo's
own ``CLAUDE.md``, so it is what every agent working in the repo actually
reads. Nothing else surfaces whether it has fallen behind the packaged source;
a stale copy silently teaches agents tools that have been retired.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self, final

from punt_vox.dirs import find_repo_root
from punt_vox.doctor_guide_row import DepositedGuide, Freshness
from punt_vox.doctor_import_line import ImportLineCheck
from punt_vox.doctor_result import CheckResult
from punt_vox.enablement import RepoEnablement
from punt_vox.enablement_state import EffectiveEnablement, EnablementState
from punt_vox.guide_stamp import GuideStamp, GuideStampVerdict
from punt_vox.path_kind import PathKind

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
# A personal scope left enabled under the project scope: its refresh is refused
# ("shared guide is managed in project scope"), so the way out is by hand.
_BY_HAND = (
    " — no command repairs a personal file while project scope is enabled;"
    " remove .punt-labs/local/vox/enabled to drop the personal scope"
)
# Used where no scope is enabled, so neither command is the single right one.
_UNSCOPED_REMEDY = (
    " — run 'vox enable --refresh' (or 'vox enable --scope project --refresh') "
    "to refresh"
)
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
        scopes = self._enabled_scopes(root, state)
        if not scopes:
            results.extend(self._dormant_results(root))
        for scope in scopes:
            results.extend(self._scope_results(root, scope, tagged=len(scopes) > 1))
        return results

    @staticmethod
    def _enabled_scopes(root: Path, state: EffectiveEnablement) -> list[_Scope]:
        """Return the scopes whose own marker is on, as Punt Kit audits them.

        The shared scope is on when its marker is, whatever a personal
        ``disabled`` marker does at run time. The personal scope is on when its
        own ``enabled`` marker is and no ``disabled`` marker turns it off.
        """
        scopes: list[_Scope] = []
        if state.shared_guide_loads:
            scopes.append("project")
        if (
            state.status != "opted_out"
            and _is_regular(root.joinpath(*_MARKERS[3]))
            and not _is_regular(root.joinpath(*_MARKERS[2]))
        ):
            scopes.append("local")
        return scopes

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

        A personal scope beside the project scope cannot be repaired by a
        command, so it only warns and names the manual step.
        """
        by_hand = tagged and scope == "local"
        remedy = _BY_HAND if by_hand else _REMEDIES[scope]
        label = f" ({scope})" if tagged else ""
        enablement = RepoEnablement.for_repo(root, scope=scope)
        return [
            DepositedGuide(
                _GUIDES[scope](root),
                f"deposited guide{label}",
                remedy,
                _freshness,
                strict=not by_hand,
            ).run(),
            ImportLineCheck(enablement, label, remedy, strict=not by_hand).run(),
        ]

    @staticmethod
    def _dormant_results(root: Path) -> list[CheckResult]:
        """Return rows for deposits found where no scope is enabled.

        They are informational: nothing loads them, and a disable keeps them on
        purpose. Each row names its scope when both exist.
        """
        guides = {
            scope: locate(root)
            for scope, locate in _GUIDES.items()
            if _may_exist(locate(root))
        }
        return [
            DepositedGuide(
                guide,
                f"deposited guide ({scope})" if len(guides) > 1 else "deposited guide",
                _UNSCOPED_REMEDY,
                _freshness,
                strict=False,
            ).run()
            for scope, guide in guides.items()
        ]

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


def _freshness(path: Path) -> Freshness:
    """Compare the guide at *path* with the packaged asset."""
    verdict = GuideStamp.for_packaged_asset().verify(path)
    if verdict is GuideStampVerdict.AGREE:
        return Freshness.AGREE
    if verdict is GuideStampVerdict.DIVERGE:
        return Freshness.DIVERGE
    return Freshness.UNSTAMPED


def _is_regular(path: Path) -> bool:
    """Return whether *path* is a regular file; an unreadable one is not."""
    try:
        return PathKind.of(path) is PathKind.FILE
    except OSError:
        return False


def _may_exist(guide: Path) -> bool:
    """Return whether *guide* is there, or cannot be told not to be."""
    try:
        return PathKind.of(guide) is not PathKind.ABSENT
    except OSError:
        return True
