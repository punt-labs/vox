"""Doctor sub-check for the per-repo deposited guide against the packaged asset.

The deposited guide (``.punt-labs/vox/CLAUDE.md``) is @-imported by the repo's
own ``CLAUDE.md``, so it is what every agent working in the repo actually
reads. Nothing else surfaces whether it has fallen behind the packaged source;
a stale copy silently teaches agents tools that have been retired.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.dirs import find_repo_root
from punt_vox.doctor_result import CheckResult
from punt_vox.enablement import RepoEnablement
from punt_vox.enablement_state import EffectiveEnablement, EnablementState
from punt_vox.guide_stamp import GuideStamp, GuideStampVerdict

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["GuideCheck"]

_REMEDIATION = (
    " — run 'vox enable --refresh' (or 'vox enable --scope project --refresh') "
    "to refresh"
)


@final
class GuideCheck:
    """Verdict for the deposited guide and the import line that loads it.

    The guide is up to date, unstamped, out of date, or missing; in an enabled
    repo the host ``CLAUDE.md`` must also carry the ``@``-import line.

    Stateless past the imports, like :class:`~punt_vox.doctor_mpv.MpvCheck`:
    the repo root and the packaged asset are located afresh on every run.
    """

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create a guide check."""
        return super().__new__(cls)

    def run(self) -> list[CheckResult]:
        """Return enablement and guide rows, or no rows outside a git repo."""
        root = find_repo_root()
        if root is None:
            return []
        state = EnablementState.resolve(root)
        results: list[CheckResult] = [self._enablement_result(state)]
        results.extend(self._guide_results(root, state))
        if state.on:
            results.append(self._import_result(root, state.status))
        return results

    def _guide_results(
        self, root: Path, state: EffectiveEnablement
    ) -> list[CheckResult]:
        """Return the guide row: freshness, a missing guide, or nothing if N/A."""
        deposited = self._deposit_path(root, state.status)
        if deposited is None:
            return [self._missing_guide()] if state.on else []
        try:
            verdict = GuideStamp.for_packaged_asset().verify(deposited)
        except OSError as exc:
            return [self._unreadable_asset(exc)]
        return [self._result(verdict)]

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

    @staticmethod
    def _deposit_path(root: Path, status: str) -> Path | None:
        """Return the active scope's deposited guide, or ``None`` if absent."""
        shared = root / ".punt-labs" / "vox" / "CLAUDE.md"
        local = root / ".punt-labs" / "local" / "vox" / "CLAUDE.md"
        # An enabled scope loads only its own guide; otherwise report either.
        candidates = {
            "enabled_local": (local,),
            "enabled_project": (shared,),
        }.get(status, (shared, local))
        for deposited in candidates:
            try:
                if deposited.is_file():
                    return deposited
            except OSError:
                continue
        return None

    @staticmethod
    def _missing_guide() -> CheckResult:
        """Return the warn row for an enabled repo whose guide file is absent."""
        return CheckResult.warn(f"deposited guide: missing{_REMEDIATION}")

    @staticmethod
    def _import_result(root: Path, status: str) -> CheckResult:
        """Check the active scope's host file for its ``@``-import line.

        Enablement registers the line in ``CLAUDE.md`` (shared) or
        ``CLAUDE.local.md`` (local); without it the guide never loads.
        """
        enablement = RepoEnablement.for_repo(
            root, scope="local" if status == "enabled_local" else "project"
        )
        writer = enablement.import_writer
        host, line = writer.path.name, writer.import_line
        try:
            is_present = writer.is_registered()
        except (OSError, ValueError):
            # UnicodeDecodeError is a ValueError: a host that cannot be read
            # cannot be shown to carry the line.
            return CheckResult.warn(f"import line: {host} unreadable{_REMEDIATION}")
        if is_present:
            return CheckResult.ok(f"import line: present in {host}")
        return CheckResult.warn(f"import line: {host} lacks {line}{_REMEDIATION}")

    @staticmethod
    def _unreadable_asset(exc: OSError) -> CheckResult:
        """Return the fail row for a broken install, naming no host path.

        ``str(exc)`` carries the asset's absolute install path; doctor rows
        report verdicts, never host locations, so only ``strerror`` is kept.
        """
        reason = (exc.strerror or type(exc).__name__).lower()
        return CheckResult.fail(
            f"deposited guide: packaged asset unreadable ({reason})"
            " — reinstall punt-vox"
        )

    @staticmethod
    def _result(verdict: GuideStampVerdict) -> CheckResult:
        """Turn a :class:`GuideStampVerdict` into the matching check line."""
        if verdict is GuideStampVerdict.AGREE:
            return CheckResult.ok("deposited guide: up to date")
        if verdict is GuideStampVerdict.DIVERGE:
            return CheckResult.fail(f"deposited guide: out of date{_REMEDIATION}")
        return CheckResult.warn(
            f"deposited guide: unstamped, freshness unknown{_REMEDIATION}"
        )
