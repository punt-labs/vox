"""What enablement needs from the files it writes, as structural interfaces.

:class:`~punt_vox.setup.enablement.RepoEnablement` depends on these, not on the
adapters that implement them:
:class:`~punt_vox.plugins.claude_code.claude_md.ClaudeMdImport`,
:class:`~punt_vox.plugins.claude_code.settings_registration.SettingsRegistration`
and :class:`~punt_vox.setup.deposited_files.VoxMarker`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

__all__ = ["ImportHost", "Marker", "SettingsFile"]


class ImportHost(Protocol):
    """The file that carries the ``@``-import line which loads the vox guide."""

    @property
    def path(self) -> Path:
        """Return the host file's path."""
        ...

    @property
    def lock_path(self) -> Path:
        """Return the lock file held while the host is rewritten."""
        ...

    @property
    def import_line(self) -> str:
        """Return the ``@``-import line this host carries."""
        ...

    def ensure_contained(
        self,
        deposits: tuple[Path, ...],
        action: str,
        *,
        files: tuple[Path, ...] = (),
    ) -> None:
        """Raise ``ValueError`` when a write to the host would land wrongly."""
        ...

    def audit(self) -> int:
        """Return how many top-level copies of the import line the host carries."""
        ...

    def register(self) -> bool:
        """Insert the import line if absent; return whether the file changed."""
        ...

    def prune(self) -> bool:
        """Remove every top-level copy; return whether the file changed."""
        ...


class SettingsFile(Protocol):
    """The Claude Code settings file that holds vox's permission rules."""

    @property
    def path(self) -> Path:
        """Return the settings file's path."""
        ...

    @property
    def lock_path(self) -> Path:
        """Return the lock file held while the settings are rewritten."""
        ...

    @property
    def rules(self) -> Mapping[str, tuple[str, ...]]:
        """Return the rules vox owns, keyed by ``permissions`` tier."""
        ...

    def register(self) -> bool:
        """Add each owned rule to its tier if absent; return whether it changed."""
        ...

    def refuse_unregistrable(self) -> None:
        """Raise ``ValueError`` when :meth:`register` would refuse; write nothing."""
        ...

    def deregister(self) -> bool:
        """Remove every owned rule from its tier; return whether it changed."""
        ...


class Marker(Protocol):
    """One marker file whose presence records an enablement state."""

    @property
    def path(self) -> Path:
        """Return the marker's path."""
        ...

    def is_present(self) -> bool:
        """Return whether the marker exists."""
        ...

    def refuse_unwritable(self) -> None:
        """Raise ``ValueError`` unless the marker can be written or removed safely."""
        ...

    def write(self) -> None:
        """Create the marker, making its directory if absent; refuse a symlink."""
        ...

    def remove(self) -> None:
        """Delete the marker; an already-absent marker is a clean no-op."""
        ...

    def purge_directory(self, keeping: str | None) -> None:
        """Delete the marker's directory, leaving the member *keeping* if named.

        *keeping* is ``None`` when nothing in the directory is kept.
        """
        ...
