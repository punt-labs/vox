"""RepoEnablements -- bind one repository's vox files into its enablement machines.

:class:`~punt_vox.enablement.RepoEnablement` decides what enable, disable and
purge do; it is handed every file it touches. This module is where those files
are named: the markers, the guide subtree, the ``@``-import host, the settings
file, the ``.gitignore`` and, for the personal scope, the guard that keeps
personal writes out of git.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.claude_md import ClaudeMdImport
from punt_vox.deposited_files import DepositedGuide, VoxMarker
from punt_vox.dirs import find_repo_root
from punt_vox.enablement import RepoEnablement
from punt_vox.enablement_parts import EnablementMarkers, ScopeFiles
from punt_vox.enablement_state import EnablementState
from punt_vox.gitignore_entry import VoxGitignore
from punt_vox.host_rule import HostRule
from punt_vox.personal_target_guard import PersonalTargetGuard
from punt_vox.settings_registration import SettingsRegistration

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.enablement_status import EnablementScope

__all__ = ["RepoEnablements"]

_SHARED_IMPORT_LINE = "@.punt-labs/vox/CLAUDE.md"
_LOCAL_IMPORT_LINE = "@.punt-labs/local/vox/CLAUDE.md"


@final
class RepoEnablements:
    """The enablement machine of each scope of the repository at one root."""

    __slots__ = ("_root",)

    _root: Path

    def __new__(cls, root: Path) -> Self:
        """Bind the repository whose top directory is *root*."""
        self = super().__new__(cls)
        self._root = root
        return self

    @classmethod
    def for_cwd(cls, scope: EnablementScope = "local") -> RepoEnablement:
        """Return the *scope* machine of the git repository enclosing cwd.

        Raises:
            ValueError: If cwd is not inside a git repository.
        """
        root = find_repo_root()
        if root is None:
            msg = "not inside a git repository; run from inside a repo"
            raise ValueError(msg)
        return cls(root).scoped(scope)

    @property
    def root(self) -> Path:
        """Return the repository's top directory."""
        return self._root

    def scoped(self, scope: EnablementScope) -> RepoEnablement:
        """Bind every vox enablement file under the root for *scope*."""
        if scope == "project":
            return self._project()
        return self._local()

    def _project(self) -> RepoEnablement:
        """Bind the shared files every clone of the repository carries."""
        root = self._root
        shared_dir = root / ".punt-labs" / "vox"
        settings = SettingsRegistration(root / ".claude" / "settings.json")
        shared_marker = self._shared_marker()
        return RepoEnablement(
            root,
            scope="project",
            markers=self._markers(shared_marker),
            files=ScopeFiles(
                import_host=ClaudeMdImport(
                    root / "CLAUDE.md",
                    _SHARED_IMPORT_LINE,
                    HostRule(self._deposits(), (settings.path, root / ".gitignore")),
                ),
                vendored=DepositedGuide(shared_dir / "CLAUDE.md", root).subtree(),
                settings=settings,
                gitignore=VoxGitignore(root),
            ),
            guard=None,
        )

    def _local(self) -> RepoEnablement:
        """Bind the personal files, each verified ignored before it is written."""
        root = self._root
        local_dir = root / ".punt-labs" / "local" / "vox"
        guard = PersonalTargetGuard(root)
        settings = SettingsRegistration(root / ".claude" / "settings.local.json")
        return RepoEnablement(
            root,
            scope="local",
            markers=self._markers(VoxMarker(local_dir / "enabled", root)),
            files=ScopeFiles(
                import_host=ClaudeMdImport(
                    root / "CLAUDE.local.md",
                    _LOCAL_IMPORT_LINE,
                    HostRule(
                        self._deposits(),
                        (settings.path, root / ".gitignore"),
                        partial(guard.verify, afresh=True),
                        lambda: (guard.exclude_file(),),
                    ),
                ),
                vendored=DepositedGuide(local_dir / "CLAUDE.md", root).subtree(),
                settings=settings,
                gitignore=VoxGitignore(root),
            ),
            guard=guard,
        )

    def _markers(self, own: VoxMarker) -> EnablementMarkers:
        """Return the repository's markers, with *own* as the scope's ``enabled``."""
        return EnablementMarkers(
            own=own,
            shared=self._shared_marker(),
            opt_out=VoxMarker.opt_out(
                self._root / ".punt-labs" / "vox" / "opt-out", self._root
            ),
            local_disabled=self._local_disabled(),
            reader=EnablementState,
        )

    def _deposits(self) -> tuple[Path, Path]:
        """Return the two directories vox deposits its guides into."""
        punt = self._root / ".punt-labs"
        return (punt / "vox", punt / "local" / "vox")

    def _shared_marker(self) -> VoxMarker:
        """Return the marker that says the whole repository has vox on."""
        return VoxMarker(self._root / ".punt-labs" / "vox" / "enabled", self._root)

    def _local_disabled(self) -> VoxMarker:
        """Return the marker that turns vox off for one clone of an enabled repo."""
        path = self._root / ".punt-labs" / "local" / "vox" / "disabled"
        return VoxMarker.local_disabled(path, self._root)
