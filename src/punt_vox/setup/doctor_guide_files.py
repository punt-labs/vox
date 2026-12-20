"""The files the guide check reads: the repository, its markers, the packaged guide.

:class:`~punt_vox.setup.doctor_guide.GuideCheck` judges what it is handed; this
module locates the repository enclosing the working directory, resolves its
enablement markers, and opens the packaged guide every deposit is compared to.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.dirs import find_repo_root
from punt_vox.core.enablement_state import EnablementState
from punt_vox.setup.doctor_guide import GuideCheck
from punt_vox.setup.doctor_guide_row import Freshness
from punt_vox.setup.doctor_result import CheckResult
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.guide_stamp import GuideStamp, GuideStampVerdict
from punt_vox.setup.installer_registry import InstallerMissingError, InstallerRegistry

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ["GuideFiles"]


@final
class GuideFiles:
    """Run the guide check on the repository enclosing the working directory.

    The repository and the packaged asset are located afresh on every run; the
    AI tool's import host comes from the installer *installers* holds.
    """

    __slots__ = ("_installers",)

    _installers: InstallerRegistry

    def __new__(cls, installers: InstallerRegistry) -> Self:
        """Create the guide-file reader."""
        self = super().__new__(cls)
        self._installers = installers
        return self

    def check(self) -> list[CheckResult]:
        """Return enablement and guide rows, or no rows outside a repository.

        A registry with no installer for the AI tool is one failed row, so
        every other doctor check still reports.
        """
        root = find_repo_root()
        if root is None:
            return []
        try:
            repo = RepoEnablements(root, self._installers)
        except InstallerMissingError as exc:
            return [CheckResult.fail(f"enablement: {exc}")]
        state = EnablementState.resolve(root)
        scopes = EnablementState.audited_scopes(root)
        return GuideCheck(repo, state, scopes, GuideFiles.packaged).run()

    @staticmethod
    def packaged() -> Callable[[Path], Freshness]:
        """Open the packaged guide and return how to compare a deposit with it.

        Raises:
            OSError: The packaged guide cannot be read.
            UnicodeDecodeError: The packaged guide is not valid UTF-8, so a
                refresh could not deposit it either.
        """
        stamp = GuideStamp.for_packaged_asset()
        stamp.stamped()
        return partial(GuideFiles._compare, stamp)

    @staticmethod
    def _compare(stamp: GuideStamp, path: Path) -> Freshness:
        """Compare the guide at *path* with the packaged asset *stamp* hashes."""
        verdict = stamp.verify(path)
        if verdict is GuideStampVerdict.AGREE:
            return Freshness.AGREE
        if verdict is GuideStampVerdict.DIVERGE:
            return Freshness.DIVERGE
        return Freshness.UNSTAMPED
