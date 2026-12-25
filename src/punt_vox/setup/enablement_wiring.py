"""RepoEnablements -- bind one repository's vox files into its enablement machines.

:class:`~punt_vox.setup.enablement.RepoEnablement` decides what enable, disable and
purge do; it is handed every file it touches. This module is where those files
are named: the markers, the guide subtree, the ``.gitignore`` and, for the
personal scope, the guard that keeps personal writes out of git. The
``@``-import host and the settings file belong to the AI tool; they come from
the installer the registry holds for it.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.dirs import find_repo_root
from punt_vox.core.enablement_state import EnablementState
from punt_vox.core.gitignore_entry import VoxGitignore
from punt_vox.core.host_rule import HostRule
from punt_vox.core.personal_target_guard import PersonalTargetGuard
from punt_vox.setup.deposited_files import DepositedGuide, VoxMarker
from punt_vox.setup.enablement import RepoEnablement
from punt_vox.setup.enablement_parts import EnablementMarkers, ScopeFiles
from punt_vox.setup.installer_registry import InstallerRegistry
from punt_vox.setup.plugin_contract import InstallSite

if TYPE_CHECKING:
    from punt_vox.core.enablement_status import EnablementScope
    from punt_vox.setup.plugin_contract import Installer, ToolFiles

__all__ = ["RepoEnablements"]


@final
class RepoEnablements:
    """The enablement machine of each scope of the repository at one root."""

    __slots__ = ("_installer", "_root")

    _root: Path
    _installer: Installer

    def __new__(cls, root: Path, installers: InstallerRegistry) -> Self:
        """Bind the repository whose top directory is *root*.

        Raises:
            LookupError: *installers* holds no installer for the default tool.
        """
        self = super().__new__(cls)
        self._root = root
        self._installer = installers.installer(InstallerRegistry.DEFAULT)
        return self

    @classmethod
    def for_cwd(
        cls, installers: InstallerRegistry, scope: EnablementScope = "local"
    ) -> RepoEnablement:
        """Return the *scope* machine of the git repository enclosing cwd.

        Raises as :meth:`enclosing` does.
        """
        return cls.enclosing(Path.cwd(), installers, scope)

    @classmethod
    def enclosing(
        cls,
        directory: Path,
        installers: InstallerRegistry,
        scope: EnablementScope = "local",
    ) -> RepoEnablement:
        """Return the *scope* machine of the git repository enclosing *directory*.

        Raises:
            ValueError: If *directory* is not inside a git repository.
            LookupError: *installers* holds no installer for the default tool.
        """
        root = find_repo_root(directory)
        if root is None:
            msg = "not inside a git repository; run from inside a repo"
            raise ValueError(msg)
        return cls(root, installers).scoped(scope)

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
        tool = self._tool_files("project", HostRule(self._deposits(), self._owned()))
        return RepoEnablement(
            root,
            scope="project",
            markers=self._markers(self._shared_marker()),
            files=ScopeFiles(
                import_host=tool.import_host,
                vendored=DepositedGuide(shared_dir / "CLAUDE.md", root).subtree(),
                settings=tool.settings,
                gitignore=VoxGitignore(root),
            ),
            guard=None,
        )

    def _local(self) -> RepoEnablement:
        """Bind the personal files, each verified ignored before it is written."""
        root = self._root
        local_dir = root / ".punt-labs" / "local" / "vox"
        guard = PersonalTargetGuard(root)
        rule = HostRule(
            self._deposits(),
            self._owned(),
            partial(guard.verify, afresh=True),
            lambda: (guard.exclude_file(),),
        )
        tool = self._tool_files("local", rule)
        return RepoEnablement(
            root,
            scope="local",
            markers=self._markers(VoxMarker(local_dir / "enabled", root)),
            files=ScopeFiles(
                import_host=tool.import_host,
                vendored=DepositedGuide(local_dir / "CLAUDE.md", root).subtree(),
                settings=tool.settings,
                gitignore=VoxGitignore(root),
            ),
            guard=guard,
        )

    def _tool_files(self, scope: EnablementScope, rule: HostRule) -> ToolFiles:
        """Return the installer's import host and settings file for *scope*."""
        return self._installer.files(InstallSite(self._root, scope, rule))

    def _owned(self) -> tuple[Path, ...]:
        """Return the files vox writes that are the same for every tool."""
        return (self._root / ".gitignore",)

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
