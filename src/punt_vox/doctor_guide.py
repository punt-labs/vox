"""Doctor sub-check for the per-repo deposited guide against the packaged asset.

The deposited guide (``.punt-labs/vox/CLAUDE.md``) is @-imported by the repo's
own ``CLAUDE.md``, so it is what every agent working in the repo actually
reads. Nothing else surfaces whether it has fallen behind the packaged source;
a stale copy silently teaches agents tools that have been retired.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self, final

from punt_vox.dirs import find_repo_root
from punt_vox.doctor_import_line import ImportLineCheck
from punt_vox.doctor_result import CheckResult
from punt_vox.enablement import RepoEnablement
from punt_vox.enablement_state import EffectiveEnablement, EnablementState
from punt_vox.guide_stamp import GuideStamp, GuideStampVerdict

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

__all__ = ["GuideCheck"]

type _Scope = Literal["project", "local"]

# Each scope's own refresh command; an unscoped ``vox enable`` selects local.
_REMEDIES: Mapping[_Scope, str] = {
    "project": " — run 'vox enable --scope project --refresh' to refresh",
    "local": " — run 'vox enable --refresh' to refresh",
}
# Used where no scope is enabled, so neither command is the single right one.
_UNSCOPED_REMEDY = (
    " — run 'vox enable --refresh' (or 'vox enable --scope project --refresh') "
    "to refresh"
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
        scopes = self._loaded_scopes(root, state)
        if not scopes:
            results.extend(self._unenabled_results(root))
            return results
        for scope in scopes:
            results.extend(self._scope_results(root, scope, tagged=len(scopes) > 1))
        return results

    @classmethod
    def _loaded_scopes(
        cls, root: Path, state: EffectiveEnablement
    ) -> tuple[_Scope, ...]:
        """Return the scopes whose guide an agent in this repo actually loads.

        A shared guide loads whenever the shared marker is on, even under a
        personal ``disabled`` marker; the personal guide loads when its own
        marker is on. Both can be on at once.
        """
        scopes: list[_Scope] = []
        if state.shared_guide_loads:
            scopes.append("project")
        if state.on and cls._is_marker(root / ".punt-labs" / "local" / "vox"):
            scopes.append("local")
        return tuple(scopes)

    @staticmethod
    def _is_marker(vox_dir: Path) -> bool:
        """Return whether *vox_dir* holds a regular ``enabled`` marker."""
        marker = vox_dir / "enabled"
        try:
            return marker.is_file() and not marker.is_symlink()
        except OSError:
            return False

    def _scope_results(
        self, root: Path, scope: _Scope, *, tagged: bool
    ) -> list[CheckResult]:
        """Return the guide and import-line rows for one loaded *scope*."""
        label = f" ({scope})" if tagged else ""
        remedy = _REMEDIES[scope]
        vox_dir = ".punt-labs/vox" if scope == "project" else ".punt-labs/local/vox"
        writer = RepoEnablement.for_repo(root, scope=scope).import_writer
        return [
            self._guide_row(root / vox_dir / "CLAUDE.md", label, remedy),
            ImportLineCheck(writer, label, remedy).run(),
        ]

    def _guide_row(self, guide: Path, label: str, remedy: str) -> CheckResult:
        """Return the row for a guide an enabled scope expects to exist."""
        name = f"deposited guide{label}"
        try:
            is_present = guide.is_file()
        except OSError as exc:
            # Not absent: refresh cannot repair a path that cannot be reached.
            reason = (exc.strerror or type(exc).__name__).lower()
            return CheckResult.warn(f"{name}: unreadable ({reason})")
        if not is_present:
            return CheckResult.warn(f"{name}: missing{remedy}")
        return self._freshness(guide, name, remedy)

    def _unenabled_results(self, root: Path) -> list[CheckResult]:
        """Return the freshness row of a guide found where no scope is enabled."""
        for guide in (
            root / ".punt-labs" / "vox" / "CLAUDE.md",
            root / ".punt-labs" / "local" / "vox" / "CLAUDE.md",
        ):
            try:
                if guide.is_file():
                    return [self._freshness(guide, "deposited guide", _UNSCOPED_REMEDY)]
            except OSError:
                continue
        return []

    @staticmethod
    def _freshness(guide: Path, name: str, remedy: str) -> CheckResult:
        """Return up to date, out of date, unstamped, or a broken-install failure."""
        try:
            verdict = GuideStamp.for_packaged_asset().verify(guide)
        except OSError as exc:
            # ``str(exc)`` carries the asset's install path; doctor rows report
            # verdicts, never host locations, so only ``strerror`` is kept.
            reason = (exc.strerror or type(exc).__name__).lower()
            return CheckResult.fail(
                f"deposited guide: packaged asset unreadable ({reason})"
                " — reinstall punt-vox"
            )
        if verdict is GuideStampVerdict.AGREE:
            return CheckResult.ok(f"{name}: up to date")
        if verdict is GuideStampVerdict.DIVERGE:
            return CheckResult.fail(f"{name}: out of date{remedy}")
        return CheckResult.warn(f"{name}: unstamped, freshness unknown{remedy}")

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
