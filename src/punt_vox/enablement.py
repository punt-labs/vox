"""Per-repo vox enablement state machine (``tool-enable-disable.md``).

:class:`RepoEnablement` is the single engine behind CLI ``vox enable`` /
``vox disable``, MCP ``mic:enablement``, and slash ``/vox enable`` /
``/vox disable``. It supports both scopes:

- ``local`` (default): personal enablement in gitignored paths
  (``.punt-labs/local/vox/``, ``CLAUDE.local.md``, ``.claude/settings.local.json``),
  verified ignored and untracked via :class:`PersonalTargetGuard` before any write.
- ``project``: shared repository enablement
  (``.punt-labs/vox/``, ``CLAUDE.md``, ``.claude/settings.json``, ``.gitignore``).

Enable never writes personal preferences (``notify``, ``provider``) into durable
``vox.md``, deposits the guide only when absent (or on ``--refresh``), and
refuses when ``.punt-labs/vox/opt-out`` is present unless cleared with
``--scope project --clear-opt-out``.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.claude_md import ClaudeMdImport
from punt_vox.deposited_files import DepositedGuide, VoxMarker
from punt_vox.dirs import find_repo_root
from punt_vox.enablement_state import (
    EffectiveEnablement,
    EnablementScope,
    EnablementState,
)
from punt_vox.gitignore_entry import VoxGitignore
from punt_vox.linked_paths import LinkFreePaths
from punt_vox.personal_target_guard import PersonalTargetGuard
from punt_vox.settings_registration import SettingsRegistration

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.vendored_ports import VendoredFiles, VendoredPlan

__all__ = ["RepoEnablement"]

_SHARED_IMPORT_LINE = "@.punt-labs/vox/CLAUDE.md"
_LOCAL_IMPORT_LINE = "@.punt-labs/local/vox/CLAUDE.md"


@final
class RepoEnablement:
    """Scoped enable/disable/purge state machine for one repository."""

    __slots__ = (
        "_gitignore",
        "_guard",
        "_import",
        "_local_disabled",
        "_marker",
        "_opt_out",
        "_repo_root",
        "_scope",
        "_settings",
        "_shared_marker",
        "_vendored",
    )

    _repo_root: Path
    _scope: EnablementScope
    _import: ClaudeMdImport
    _marker: VoxMarker
    _shared_marker: VoxMarker
    _opt_out: VoxMarker
    _local_disabled: VoxMarker
    _vendored: VendoredFiles
    _settings: SettingsRegistration
    _gitignore: VoxGitignore
    _guard: PersonalTargetGuard | None

    def __new__(
        cls,
        repo_root: Path,
        *,
        scope: EnablementScope = "local",
        import_writer: ClaudeMdImport,
        marker: VoxMarker,
        shared_marker: VoxMarker,
        opt_out: VoxMarker,
        local_disabled: VoxMarker,
        vendored: VendoredFiles,
        settings: SettingsRegistration,
        gitignore: VoxGitignore,
        guard: PersonalTargetGuard | None = None,
    ) -> Self:
        """Assemble a repo enablement state machine from its components."""
        self = super().__new__(cls)
        self._repo_root = repo_root
        self._scope = scope
        self._import = import_writer
        self._marker = marker
        self._shared_marker = shared_marker
        self._opt_out = opt_out
        self._local_disabled = local_disabled
        self._vendored = vendored
        self._settings = settings
        self._gitignore = gitignore
        self._guard = guard
        return self

    @classmethod
    def for_repo(
        cls,
        repo_root: Path,
        *,
        scope: EnablementScope = "local",
    ) -> Self:
        """Bind every vox enablement artifact under *repo_root* for *scope*."""
        shared_dir = repo_root / ".punt-labs" / "vox"
        local_dir = repo_root / ".punt-labs" / "local" / "vox"
        shared_marker = VoxMarker(shared_dir / "enabled", repo_root)
        opt_out = VoxMarker.opt_out(shared_dir / "opt-out", repo_root)
        local_disabled = VoxMarker.local_disabled(local_dir / "disabled", repo_root)
        gitignore = VoxGitignore(repo_root)

        if scope == "project":
            return cls(
                repo_root,
                scope="project",
                import_writer=ClaudeMdImport(
                    repo_root / "CLAUDE.md", _SHARED_IMPORT_LINE
                ),
                marker=shared_marker,
                shared_marker=shared_marker,
                opt_out=opt_out,
                local_disabled=local_disabled,
                vendored=DepositedGuide(shared_dir / "CLAUDE.md", repo_root).subtree(),
                settings=SettingsRegistration(repo_root / ".claude" / "settings.json"),
                gitignore=gitignore,
                guard=None,
            )

        return cls(
            repo_root,
            scope="local",
            import_writer=ClaudeMdImport(
                repo_root / "CLAUDE.local.md", _LOCAL_IMPORT_LINE
            ),
            marker=VoxMarker(local_dir / "enabled", repo_root),
            shared_marker=shared_marker,
            opt_out=opt_out,
            local_disabled=local_disabled,
            vendored=DepositedGuide(local_dir / "CLAUDE.md", repo_root).subtree(),
            settings=SettingsRegistration(
                repo_root / ".claude" / "settings.local.json"
            ),
            gitignore=gitignore,
            guard=PersonalTargetGuard(repo_root),
        )

    @classmethod
    def for_cwd(cls, *, scope: EnablementScope = "local") -> Self:
        """Bind every vox enablement artifact for the git repo enclosing cwd.

        Raises:
            ValueError: If cwd is not inside a git repository.
        """
        root = find_repo_root()
        if root is None:
            msg = "not inside a git repository; run from inside a repo"
            raise ValueError(msg)
        return cls.for_repo(root, scope=scope)

    @property
    def root(self) -> Path:
        """Return the repository root path."""
        return self._repo_root

    @property
    def marker_path(self) -> Path:
        """Return the scope's enabled marker path."""
        return self._marker.path

    @property
    def settings_path(self) -> Path:
        """Return the scope's settings file path."""
        return self._settings.path

    @property
    def permission_rules(self) -> Mapping[str, tuple[str, ...]]:
        """Return the permission rules owned by this enablement."""
        return self._settings.rules

    @property
    def import_line(self) -> str:
        """Return the canonical ``@``-import line for this scope."""
        return self._import.import_line

    @property
    def effective_state(self) -> EffectiveEnablement:
        """Return the repository's current effective enablement state."""
        return EnablementState.resolve(self._repo_root)

    def is_enabled(self) -> bool:
        """Return whether vox is effectively on in this repository."""
        return EnablementState.resolve(self._repo_root).on

    @property
    def _deposits(self) -> tuple[Path, ...]:
        """Return the directories vox deposits its own files in, both scopes."""
        punt_labs = self._repo_root / ".punt-labs"
        return (punt_labs / "vox", punt_labs / "local" / "vox")

    @property
    def _written_files(self) -> tuple[Path, ...]:
        """Return the files outside the deposits that enable or disable rewrite.

        Personal scope also adds ignore rules to git's own exclude file.
        """
        shared = (self._settings.path, self._repo_root / ".gitignore")
        if self._guard is None:
            return shared
        return (*shared, self._guard.exclude_file())

    def _refuse_linked_paths(self, *, writes_gitignore: bool) -> None:
        """Raise ``ValueError`` when any path the call writes lies behind a link.

        Run first by enable and disable, before a file or a lock file is
        created: every directory and file below the repository root that the
        call will write, or take a lock beside, is walked once, so a link at
        ``.punt-labs``, ``.claude`` or the settings file is refused with the
        repository as it was. The host (``CLAUDE.md``) may be a link; the
        containment rules of :class:`~punt_vox.host_link.HostLink` decide it.
        """
        # The markers refuse a link at their own leaf, with a message of their
        # own, so only the directory that holds them is walked here.
        paths = [self._marker.path.parent, self._settings.path]
        if writes_gitignore:
            paths.append(self._repo_root / ".gitignore")
            paths.append(self._gitignore.lock_path)
        LinkFreePaths(self._repo_root, *paths).refuse_links()

    @staticmethod
    def _refuse_unwritable(*markers: VoxMarker) -> None:
        """Raise ``ValueError`` unless each of *markers* can be written or removed.

        Callers name exactly the markers the call will write or remove, and
        check them before any file changes, so a committed link or directory at
        one of them is refused with the tree as it was, and one at a marker the
        call leaves alone does not stop it.
        """
        for marker in markers:
            marker.refuse_unwritable()

    def _verify_personal_targets(self, deposit: VendoredPlan) -> None:
        """Verify all personal-scope targets are gitignored and untracked (TED-8)."""
        if self._guard is None:
            return
        self._guard.verify(
            self._marker.path,
            *deposit.paths,
            self._local_disabled.path,
            self._import.path,
            self._settings.path,
        )
        self._guard.cover_locks(self._import.lock_path, self._settings.lock_path)

    def enable(
        self,
        *,
        refresh: bool = False,
        clear_opt_out: bool = False,
    ) -> EffectiveEnablement:
        """Turn vox on in this repository for the configured scope.

        Refuses if ``.punt-labs/vox/opt-out`` exists unless ``scope == "project"``
        and ``clear_opt_out=True`` (TED-23). Plain ``enable`` deposits the guide
        only when absent; ``refresh=True`` updates the guide in place and prunes
        what the previous inventory listed and this version no longer ships
        (TED-11, PLD-9).
        """
        if clear_opt_out and self._scope != "project":
            msg = "--clear-opt-out requires --scope project"
            raise ValueError(msg)

        if self._opt_out.is_present() and not clear_opt_out:
            msg = (
                f"vox is opted out in this repository ({self._opt_out.path}); "
                "run 'vox enable --scope project --clear-opt-out' to re-enable"
            )
            raise ValueError(msg)

        self._refuse_linked_paths(writes_gitignore=self._scope == "project")
        if self._scope == "local":
            self._enable_local(refresh=refresh)
        else:
            clearing = (self._opt_out,) if clear_opt_out else ()
            self._refuse_unwritable(self._marker, *clearing)
            self._enable_project(refresh=refresh)
            if clear_opt_out:
                self._opt_out.remove()
        return EnablementState.resolve(self._repo_root)

    def _enable_local(self, *, refresh: bool) -> None:
        """Execute personal-scope enable (TED-8, TED-9)."""
        if self._shared_marker.is_present():
            if refresh:
                msg = (
                    "shared guide is managed in project scope; "
                    "run 'vox enable --scope project --refresh' to refresh it"
                )
                raise ValueError(msg)
            self._refuse_unwritable(self._local_disabled)
            if self._guard is not None:
                self._guard.verify(self._local_disabled.path)
            self._local_disabled.remove()
            return
        self._refuse_unwritable(self._marker, self._local_disabled)
        deposit = self._plan(refresh=refresh)
        self._verify_personal_targets(deposit)
        self._local_disabled.remove()
        deposit.apply()
        self._import.register()
        self._settings.register()
        self._marker.write()

    def _enable_project(self, *, refresh: bool) -> None:
        """Execute shared-scope enable (TED-7, TED-9, TED-11)."""
        deposit = self._plan(refresh=refresh)
        self._gitignore.refuse_unwritable()
        self._gitignore.ensure()
        deposit.apply()
        self._import.register()
        self._settings.register()
        self._marker.write()

    def _plan(self, *, refresh: bool) -> VendoredPlan:
        """Return the deposit, once every check that can refuse enable has run.

        The host link, the vendored files, the host's import edit and the
        settings file are all checked here, before any file changes, so a
        refusal leaves the repository exactly as it was.
        """
        self._import.ensure_contained(
            self._deposits, "enable", files=self._written_files
        )
        deposit = self._vendored.plan(refresh=refresh)
        self._import.refuse_unregistrable()
        self._settings.refuse_unregistrable()
        return deposit

    def disable(self, *, opt_out: bool = False) -> EffectiveEnablement:
        """Turn vox off for the configured scope (TED-10, TED-23)."""
        if opt_out and self._scope != "project":
            msg = "--opt-out requires --scope project"
            raise ValueError(msg)

        self._refuse_linked_paths(writes_gitignore=False)
        # A host link that leaves its directory is refused before any file
        # changes, settings included (TED-15).
        self._import.ensure_contained(
            self._deposits, "disable", files=self._written_files
        )
        if self._scope == "local":
            # Local disable writes ``disabled`` only over a project enable.
            writing = (
                (self._local_disabled,) if self._shared_marker.is_present() else ()
            )
            self._refuse_unwritable(self._marker, *writing)
            self._disable_local()
        else:
            opting_out = (self._opt_out,) if opt_out else ()
            self._refuse_unwritable(self._marker, *opting_out)
            self._disable_project(opt_out=opt_out)
        return EnablementState.resolve(self._repo_root)

    def _disable_local(self) -> None:
        """Execute personal-scope disable (TED-8, TED-10)."""
        if self._guard is not None:
            self._verify_disable_targets(self._guard)
        if self._import.path.exists():
            self._import.prune()
        self._marker.remove()
        if self._settings.path.exists():
            self._settings.deregister()
        if self._shared_marker.is_present():
            self._local_disabled.write()

    def _verify_disable_targets(self, guard: PersonalTargetGuard) -> None:
        """Verify what personal disable rewrites or removes, and cover its locks."""
        targets: list[Path] = [
            p
            for p in (self._marker.path, self._import.path, self._settings.path)
            if p.exists() or p.is_symlink()
        ]
        if self._shared_marker.is_present():
            targets.append(self._local_disabled.path)
        if targets:
            guard.verify(*targets)
        # Only the import and settings writers take a lock, and only when
        # their file exists to be rewritten.
        guard.cover_locks(
            *(
                writer.lock_path
                for writer in (self._import, self._settings)
                if writer.path.exists()
            )
        )

    def _disable_project(self, *, opt_out: bool) -> None:
        """Execute shared-scope disable and optional opt-out (TED-10, TED-23)."""
        self._import.prune()
        self._marker.remove()
        self._settings.deregister()
        if opt_out:
            self._opt_out.write()

    def purge(self) -> EffectiveEnablement:
        """Disable and delete the scope's vox directory subtree."""
        target_dir = self._marker.path.parent
        repo_resolved = self._repo_root.resolve()
        if (
            target_dir.is_symlink()
            or target_dir.parent.is_symlink()
            or (
                target_dir.exists()
                and not target_dir.resolve().is_relative_to(repo_resolved)
            )
        ):
            msg = f"refusing to purge symlinked or external directory {target_dir}"
            raise ValueError(msg)
        if self._guard is not None and target_dir.exists():
            self._guard.verify_dir_untracked(target_dir)
        self.disable()
        if target_dir.exists():
            self._remove_subtree(target_dir)
        return EnablementState.resolve(self._repo_root)

    def _remove_subtree(self, target_dir: Path) -> None:
        """Delete *target_dir*, preserving ``local/vox/disabled`` if project-on."""
        if not (self._scope == "local" and self._shared_marker.is_present()):
            shutil.rmtree(target_dir)
            return
        for entry in target_dir.iterdir():
            if entry == self._local_disabled.path:
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink()
