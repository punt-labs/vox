"""The files one enablement scope owns, grouped by what enablement does with them.

:class:`~punt_vox.setup.enablement.RepoEnablement` reads state from markers and
writes the guide, the ``@``-import, the settings and the ``.gitignore``.
:class:`EnablementMarkers` holds the markers with the reader that turns them
into an effective state; :class:`ScopeFiles` holds the files a scope writes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.enablement_status import EffectiveEnablement, StateReader
    from punt_vox.setup.enablement_files import ImportHost, Marker, SettingsFile
    from punt_vox.setup.enablement_guards import GitignoreFile
    from punt_vox.setup.vendored_ports import VendoredFiles

__all__ = ["EnablementMarkers", "ScopeFiles"]


@final
@dataclass(frozen=True, slots=True)
class EnablementMarkers:
    """The markers that record enablement, and the reader that resolves them.

    *own* is the scope's ``enabled`` marker; in the project scope it is the
    same file as *shared*.
    """

    own: Marker
    shared: Marker
    opt_out: Marker
    local_disabled: Marker
    reader: StateReader

    def effective(self, repo_root: Path) -> EffectiveEnablement:
        """Return the repository's effective enablement as the markers record it."""
        return self.reader.resolve(repo_root)


@final
@dataclass(frozen=True, slots=True)
class ScopeFiles:
    """The files a scope writes when it enables vox and clears when it disables."""

    import_host: ImportHost
    vendored: VendoredFiles
    settings: SettingsFile
    gitignore: GitignoreFile

    def register(self) -> None:
        """Add the ``@``-import line, then vox's permission rules."""
        self.import_host.register()
        self.settings.register()

    def lock_paths(self, *, existing_only: bool = False) -> tuple[Path, ...]:
        """Return the locks the import host and settings take while rewritten.

        With *existing_only*, a writer whose file is absent is left out: it
        takes no lock because there is nothing to rewrite.
        """
        return tuple(
            writer.lock_path
            for writer in (self.import_host, self.settings)
            if not existing_only or writer.path.exists()
        )
