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
    from collections.abc import Callable, Mapping
    from pathlib import Path

__all__ = ["GuideCheck"]

type _Scope = Literal["project", "local"]

# Each scope's own refresh command; an unscoped ``vox enable`` selects local.
_REMEDIES: Mapping[_Scope, str] = {
    "project": " — run 'vox enable --scope project --refresh' to refresh",
    "local": " — run 'vox enable --refresh' to refresh",
}
_GUIDES: Mapping[_Scope, Callable[[Path], Path]] = {
    "project": lambda root: root / ".punt-labs" / "vox" / "CLAUDE.md",
    "local": lambda root: root / ".punt-labs" / "local" / "vox" / "CLAUDE.md",
}
# Used where no scope is enabled, so neither command is the single right one.
_UNSCOPED_REMEDY = (
    " — run 'vox enable --refresh' (or 'vox enable --scope project --refresh') "
    "to refresh"
)


def _reason(exc: OSError | UnicodeDecodeError) -> str:
    """Return why a read failed, without the path the exception carries."""
    if isinstance(exc, UnicodeDecodeError):
        return "not valid utf-8"
    return (exc.strerror or type(exc).__name__).lower()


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
        scope = self._loaded_scope(state)
        if scope is None:
            results.extend(self._unenabled_results(root))
        else:
            results.extend(self._scope_results(root, scope))
        return results

    @staticmethod
    def _loaded_scope(state: EffectiveEnablement) -> _Scope | None:
        """Return the scope whose guide an agent in this repo actually loads.

        The shared marker is authoritative: while it is on, the shared guide
        loads, even under a personal ``disabled`` marker, and no command repairs
        a personal file (a personal refresh is refused), so none is reported.
        """
        if state.shared_guide_loads:
            return "project"
        return "local" if state.on else None

    @staticmethod
    def _unreadable_marker_rows(root: Path) -> list[CheckResult]:
        """Return a warning for each marker whose state could not be read.

        Enablement resolution reads an unreadable marker as absent, which would
        report a repository vox is enabled in as off.
        """
        reasons: dict[str, None] = {}
        for marker in (
            root / ".punt-labs" / "vox" / "opt-out",
            root / ".punt-labs" / "vox" / "enabled",
            root / ".punt-labs" / "local" / "vox" / "disabled",
            root / ".punt-labs" / "local" / "vox" / "enabled",
        ):
            try:
                marker.is_file()
            except OSError as exc:
                reasons[_reason(exc)] = None
        return [
            CheckResult.warn(f"enablement marker unreadable ({r})") for r in reasons
        ]

    def _scope_results(self, root: Path, scope: _Scope) -> list[CheckResult]:
        """Return the guide and import-line rows for the loaded *scope*."""
        remedy = _REMEDIES[scope]
        enablement = RepoEnablement.for_repo(root, scope=scope)
        return [
            self._guide_row(_GUIDES[scope](root), "deposited guide", remedy),
            ImportLineCheck(enablement, "", remedy).run(),
        ]

    def _guide_row(self, guide: Path, name: str, remedy: str) -> CheckResult:
        """Return the row for a guide an enabled scope expects to exist."""
        try:
            is_present = guide.is_file()
        except OSError as exc:
            # Not absent: refresh cannot repair a path that cannot be reached.
            return CheckResult.warn(f"{name}: unreadable ({_reason(exc)})")
        if not is_present:
            return CheckResult.warn(f"{name}: missing{remedy}")
        return self._freshness(guide, name, remedy)

    def _unenabled_results(self, root: Path) -> list[CheckResult]:
        """Return the freshness rows of guides found where no scope is enabled.

        Each row names its scope when both deposits exist, so their rows can be
        told apart.
        """
        guides = {
            scope: locate(root)
            for scope, locate in _GUIDES.items()
            if self._may_exist(locate(root))
        }
        return [
            self._guide_row(
                guide,
                f"deposited guide ({scope})" if len(guides) > 1 else "deposited guide",
                _UNSCOPED_REMEDY,
            )
            for scope, guide in guides.items()
        ]

    @staticmethod
    def _may_exist(guide: Path) -> bool:
        """Return whether *guide* is a file, or cannot be told not to be one."""
        try:
            return guide.is_file()
        except OSError:
            return True

    @classmethod
    def _freshness(cls, guide: Path, name: str, remedy: str) -> CheckResult:
        """Return up to date, out of date, unstamped, or an unreadable-file row."""
        verdict = cls._verdict(guide, name)
        if isinstance(verdict, CheckResult):
            return verdict
        if verdict is GuideStampVerdict.AGREE:
            return CheckResult.ok(f"{name}: up to date")
        if verdict is GuideStampVerdict.DIVERGE:
            return CheckResult.fail(f"{name}: out of date{remedy}")
        return CheckResult.warn(f"{name}: unstamped, freshness unknown{remedy}")

    @staticmethod
    def _verdict(guide: Path, name: str) -> GuideStampVerdict | CheckResult:
        """Return the stamp verdict, or the row for a file that cannot be read.

        The asset is read first: a broken install is the fault to report, and
        no refresh repairs it. An unreadable deposit is told apart from an
        unstamped one, which :meth:`GuideStamp.read` reports alike.
        """
        stamp = GuideStamp.for_packaged_asset()
        try:
            stamp.packaged_hash()
        except OSError as exc:
            # ``str(exc)`` carries the asset's install path; doctor rows report
            # verdicts, never host locations, so only ``strerror`` is kept.
            return CheckResult.fail(
                f"{name}: packaged asset unreadable ({_reason(exc)})"
                " — reinstall punt-vox"
            )
        try:
            guide.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return CheckResult.warn(f"{name}: unreadable ({_reason(exc)})")
        return stamp.verify(guide)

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
