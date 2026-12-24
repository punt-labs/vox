"""The settings files one directory reads and writes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core import dirs
from punt_vox.core.config import ConfigStore
from punt_vox.core.types.session_view import SessionView
from punt_vox.core.vibe_state import VibeState

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["RepoSettings"]


@final
class RepoSettings:
    """What a directory's settings files say: the default for its sessions."""

    __slots__ = ("_found", "_root")

    _found: Path | None  # None: vox is not set up here.
    _root: Path

    def __new__(cls, root: Path) -> Self:
        """Look from *root*, the absolute directory a client works in."""
        self = super().__new__(cls)
        self._root = root
        self._found = ConfigStore.hook_dir(root)
        return self

    def view(self) -> SessionView:
        """Return the settings a session with no vibe of its own goes by.

        A file that cannot be read counts as empty and is named in the view.
        """
        held, unreadable = ConfigStore.read_reporting(self._source, start=self._root)
        return SessionView(
            notify=held.notify,
            speak=held.speak,
            vibe=VibeState(held.vibe_mode, held.vibe, held.vibe_tags),
            repo_name=held.repo_name,
            configured=self._found is not None,
            unreadable=unreadable,
        )

    def refuse_unreadable(self) -> None:
        """Raise when a settings file read here cannot be.

        Raises:
            ConfigUnreadableError: If a file cannot be read.
            ConfigEncodingError: If a file is not UTF-8.
        """
        ConfigStore.refuse_unreadable(self._source)

    def write(self, updates: dict[str, str]) -> None:
        """Write *updates*, unless a settings file here cannot be read.

        Raises:
            ConfigUnreadableError: If a file cannot be read.
            ConfigEncodingError: If a file is not UTF-8.
            OSError: If the settings cannot be written.
            ValueError: If the files cannot hold a value.
        """
        # Read first: a refused change must not seed the repo's config.
        ConfigStore.refuse_unreadable(dirs.find_config_dir(self._root))
        ConfigStore(
            dirs.writable_config_dir(self._root), start=self._root
        ).write_fields(updates)

    @property
    def _source(self) -> Path:
        """Return the directory read from: the one here, else the user's global one."""
        return self._found or dirs.resolve_config_dir(self._root)
