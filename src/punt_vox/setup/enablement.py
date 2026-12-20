"""Per-repo vox enablement state machine (``tool-enable-disable.md``).

:class:`RepoEnablement` is the single engine behind CLI ``vox enable`` /
``vox disable``, MCP ``mic:enablement``, and slash ``/vox enable`` /
``/vox disable``. It supports both scopes:

- ``local`` (default): personal enablement in gitignored paths
  (``.punt-labs/local/vox/``, ``CLAUDE.local.md``, ``.claude/settings.local.json``),
  verified ignored and untracked before any write by the
  :class:`~punt_vox.setup.enablement_guards.PersonalGuard` it is handed.
- ``project``: shared repository enablement
  (``.punt-labs/vox/``, ``CLAUDE.md``, ``.claude/settings.json``, ``.gitignore``).

Enable never writes personal preferences (``notify``, ``provider``) into durable
``vox.md``, deposits the guide only when absent (or on ``--refresh``), and
refuses when ``.punt-labs/vox/opt-out`` is present unless cleared with
``--scope project --clear-opt-out``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.enablement_status import EffectiveEnablement, EnablementScope
from punt_vox.setup.refresh_blocker import BlockerReason, RefreshBlocker
from punt_vox.setup.written_paths import WrittenPaths

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.setup.enablement_files import ImportHost, Marker
    from punt_vox.setup.enablement_guards import PersonalGuard
    from punt_vox.setup.enablement_parts import EnablementMarkers, ScopeFiles
    from punt_vox.setup.vendored_ports import VendoredPlan

__all__ = ["RepoEnablement"]


@final
class RepoEnablement:
    """Scoped enable/disable/purge state machine for one repository."""

    __slots__ = (
        "_files",
        "_guard",
        "_markers",
        "_paths",
        "_repo_root",
        "_scope",
        "_stage",
    )

    _repo_root: Path
    _scope: EnablementScope
    _markers: EnablementMarkers
    _files: ScopeFiles
    _guard: PersonalGuard | None
    _stage: BlockerReason
    _paths: WrittenPaths

    def __new__(
        cls,
        repo_root: Path,
        *,
        scope: EnablementScope = "local",
        markers: EnablementMarkers,
        files: ScopeFiles,
        guard: PersonalGuard | None = None,  # None: project files are shared.
    ) -> Self:
        """Assemble a repo enablement state machine from its components."""
        self = super().__new__(cls)
        self._repo_root = repo_root
        self._scope = scope
        self._markers = markers
        self._files = files
        self._guard = guard
        self._stage = BlockerReason.OPTED_OUT
        self._paths = WrittenPaths(
            repo_root,
            markers.own.path,
            files.settings.path,
            (markers.local_disabled.path, files.import_host.path),
            None if guard is None else guard.exclude_file,
        )
        return self

    @property
    def root(self) -> Path:
        """Return the repository root path."""
        return self._repo_root

    @property
    def marker_path(self) -> Path:
        """Return the scope's enabled marker path."""
        return self._markers.own.path

    @property
    def settings_path(self) -> Path:
        """Return the scope's settings file path."""
        return self._files.settings.path

    @property
    def permission_rules(self) -> Mapping[str, tuple[str, ...]]:
        """Return the permission rules owned by this enablement."""
        return self._files.settings.rules

    @property
    def import_writer(self) -> ImportHost:
        """Return the host-file import this scope registers (path, line, state)."""
        return self._files.import_host

    def refresh_blocker(self) -> RefreshBlocker | None:
        """Return what would stop ``enable --refresh``, or ``None``; writes nothing.

        Runs the checks a refresh runs before it changes a file, in the order it
        runs them, so a diagnostic and the command cannot disagree about whether
        a refresh would go through.
        """
        self._stage = BlockerReason.OPTED_OUT
        try:
            # First, so that nothing else reads the host before it is known to
            # stay inside the repository, whatever else would stop a refresh.
            self._contain()
        except (ValueError, OSError) as exc:
            return RefreshBlocker.raised(self._stage, exc, contained=False)
        try:
            if self._markers.opt_out.is_present():
                return RefreshBlocker(BlockerReason.OPTED_OUT)
            if self._scope == "project":
                self._preflight_project((), refresh=True)
            elif self._markers.shared.is_present():
                return RefreshBlocker(BlockerReason.MANAGED_IN_PROJECT)
            else:
                deposit = self._preflight_local(refresh=True)
                self._stage = BlockerReason.PERSONAL_TARGET
                if self._guard is not None:
                    self._guard.refuse_unfixable(
                        *self._paths.personal_targets(deposit.paths)
                    )
        except (ValueError, OSError) as exc:
            return RefreshBlocker.raised(self._stage, exc)
        return None

    @property
    def effective_state(self) -> EffectiveEnablement:
        """Return the repository's current effective enablement state."""
        return self._markers.effective(self._repo_root)

    def _refuse_links(
        self,
        *,
        removing: bool = False,
        extra: tuple[Path, ...] = (),
        extra_locks: tuple[Path, ...] = (),
    ) -> None:
        """Raise ``ValueError`` when a path this branch writes lies behind a link.

        Run first by enable and disable, before a file or a lock file is
        created, on the paths the branch about to run writes and no others, so a
        link beside a file the branch leaves alone does not stop it. Those are
        the directory holding the scope's marker and guide, the settings file,
        and the locks taken beside the host and the settings file, plus *extra*
        and *extra_locks*. A lock path that holds anything but a regular file is
        refused too, before the deposit is applied and the lock is taken.
        The markers and the host refuse a link at their own leaf, with a message
        of their own, and the host may be a link, which
        :class:`~punt_vox.plugins.claude_code.host_link.HostLink` decides.

        *removing* is disable in personal scope, which rewrites the host and the
        settings only when they exist, so a link at a path it would not write
        does not stop it.
        """
        paths = [self._markers.own.path.parent]
        locks = list(extra_locks)
        if not removing or self._files.import_host.path.exists():
            locks.append(self._files.import_host.lock_path)
        if not removing or self._files.settings.path.exists():
            paths.append(self._files.settings.path)
            locks.append(self._files.settings.lock_path)
        self._paths.refuse_links(*paths, *locks, *extra)
        self._paths.refuse_unlockable(*locks)

    def _verify_personal_targets(self, deposit: VendoredPlan) -> None:
        """Verify all personal-scope targets are gitignored and untracked (TED-8)."""
        if self._guard is None:
            return
        self._guard.verify(*self._paths.personal_targets(deposit.paths))
        self._guard.cover_locks(*self._files.lock_paths())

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

        if self._markers.opt_out.is_present() and not clear_opt_out:
            msg = (
                f"vox is opted out in this repository ({self._markers.opt_out.path}); "
                "run 'vox enable --scope project --clear-opt-out' to re-enable"
            )
            raise ValueError(msg)

        if self._scope == "local":
            self._enable_local(refresh=refresh)
        else:
            clearing = (self._markers.opt_out,) if clear_opt_out else ()
            self._paths.refuse_unwritable(self._markers.own, *clearing)
            self._enable_project(refresh=refresh)
            if clear_opt_out:
                self._markers.opt_out.remove()
        return self._markers.effective(self._repo_root)

    def _enable_local(self, *, refresh: bool) -> None:
        """Execute personal-scope enable (TED-8, TED-9)."""
        if self._markers.shared.is_present():
            if refresh:
                msg = (
                    "shared guide is managed in project scope; "
                    "run 'vox enable --scope project --refresh' to refresh it"
                )
                raise ValueError(msg)
            self._paths.refuse_links(self._markers.local_disabled.path.parent)
            self._paths.refuse_unwritable(self._markers.local_disabled)
            if self._guard is not None:
                self._guard.verify(self._markers.local_disabled.path)
            self._markers.local_disabled.remove()
            return
        deposit = self._preflight_local(refresh=refresh)
        self._verify_personal_targets(deposit)
        self._markers.local_disabled.remove()
        deposit.apply()
        self._files.register()
        self._markers.own.write()

    def _enable_project(self, *, refresh: bool) -> None:
        """Execute shared-scope enable (TED-7, TED-9, TED-11)."""
        deposit = self._preflight_project((), refresh=refresh)
        self._files.gitignore.ensure()
        deposit.apply()
        self._files.register()
        self._markers.own.write()

    def _preflight_local(self, *, refresh: bool) -> VendoredPlan:
        """Return the personal deposit, once every check that can refuse it has run."""
        self._stage = BlockerReason.LINKED_PATH
        self._refuse_links()
        self._stage = BlockerReason.UNWRITABLE_MARKER
        self._paths.refuse_unwritable(self._markers.own, self._markers.local_disabled)
        return self._plan(refresh=refresh)

    def _preflight_project(
        self, clearing: tuple[Marker, ...], *, refresh: bool
    ) -> VendoredPlan:
        """Return the shared deposit, once every check that can refuse it has run."""
        self._stage = BlockerReason.UNWRITABLE_MARKER
        self._paths.refuse_unwritable(self._markers.own, *clearing)
        self._stage = BlockerReason.LINKED_PATH
        self._refuse_links(
            extra=(self._repo_root / ".gitignore",),
            extra_locks=(self._files.gitignore.lock_path,),
        )
        deposit = self._plan(refresh=refresh)
        self._stage = BlockerReason.UNWRITABLE_MARKER
        self._files.gitignore.refuse_unwritable()
        return deposit

    def _contain(self) -> None:
        """Raise unless the host and every file enable writes stay in the repository."""
        # Naming git's exclude file asks git, so it is a personal-target step.
        self._stage = BlockerReason.PERSONAL_TARGET
        written = self._paths.written_files()
        self._stage = BlockerReason.HOST_LINK
        self._files.import_host.ensure_contained(
            self._paths.deposits(), "enable", files=written
        )

    def _plan(self, *, refresh: bool) -> VendoredPlan:
        """Return the deposit, once every check that can refuse enable has run.

        The host link, the vendored files, the host's import edit and the
        settings file are all checked here, before any file changes, so a
        refusal leaves the repository exactly as it was.
        """
        self._contain()
        self._stage = BlockerReason.GUIDE_PATH
        deposit = self._files.vendored.plan(refresh=refresh)
        self._stage = BlockerReason.HOST_UNREADABLE
        self._files.import_host.audit()
        self._stage = BlockerReason.SETTINGS
        self._files.settings.refuse_unregistrable()
        return deposit

    def disable(self, *, opt_out: bool = False) -> EffectiveEnablement:
        """Turn vox off for the configured scope (TED-10, TED-23)."""
        if opt_out and self._scope != "project":
            msg = "--opt-out requires --scope project"
            raise ValueError(msg)

        self._refuse_links(removing=self._scope == "local")
        # A host link that leaves its directory is refused before any file
        # changes, settings included (TED-15).
        self._files.import_host.ensure_contained(
            self._paths.deposits(), "disable", files=self._paths.written_files()
        )
        if self._scope == "local":
            # Local disable writes ``disabled`` only over a project enable.
            writing = (
                (self._markers.local_disabled,)
                if self._markers.shared.is_present()
                else ()
            )
            self._paths.refuse_unwritable(self._markers.own, *writing)
            self._disable_local()
        else:
            opting_out = (self._markers.opt_out,) if opt_out else ()
            self._paths.refuse_unwritable(self._markers.own, *opting_out)
            self._disable_project(opt_out=opt_out)
        return self._markers.effective(self._repo_root)

    def _disable_local(self) -> None:
        """Execute personal-scope disable (TED-8, TED-10)."""
        if self._guard is not None:
            self._verify_disable_targets(self._guard)
        if self._files.import_host.path.exists():
            self._files.import_host.prune()
        self._markers.own.remove()
        if self._files.settings.path.exists():
            self._files.settings.deregister()
        if self._markers.shared.is_present():
            self._markers.local_disabled.write()

    def _verify_disable_targets(self, guard: PersonalGuard) -> None:
        """Verify what personal disable rewrites or removes, and cover its locks."""
        targets: list[Path] = [
            p
            for p in (
                self._markers.own.path,
                self._files.import_host.path,
                self._files.settings.path,
            )
            if p.exists() or p.is_symlink()
        ]
        if self._markers.shared.is_present():
            targets.append(self._markers.local_disabled.path)
        if targets:
            guard.verify(*targets)
        guard.cover_locks(*self._files.lock_paths(existing_only=True))

    def _disable_project(self, *, opt_out: bool) -> None:
        """Execute shared-scope disable and optional opt-out (TED-10, TED-23)."""
        self._files.import_host.prune()
        self._markers.own.remove()
        self._files.settings.deregister()
        if opt_out:
            self._markers.opt_out.write()

    def purge(self) -> EffectiveEnablement:
        """Disable and delete the scope's vox directory subtree."""
        target_dir = self._markers.own.path.parent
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
            self._remove_subtree()
        return self._markers.effective(self._repo_root)

    def _remove_subtree(self) -> None:
        """Delete the scope's vox directory, keeping ``disabled`` if project-on.

        Removed without following a link, so a directory swapped for one after
        the checks in :meth:`purge` is refused rather than emptied.
        """
        keeping = self._scope == "local" and self._markers.shared.is_present()
        self._markers.own.purge_directory(
            self._markers.local_disabled.path.name if keeping else None
        )
