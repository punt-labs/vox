"""Locate the vox config directory a server-side read or write from cwd uses."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.core import dirs

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["ConfigDir"]


@final
class ConfigDir:
    """The two config directories the MCP server resolves from its cwd.

    Each lookup goes through the ``dirs`` module at call time, so a test that
    redirects ``punt_vox.core.dirs`` is honoured on the next call.
    """

    __slots__ = ()

    @staticmethod
    def resolve() -> Path:
        """Return the config dir a read from cwd uses: the repo's, else the global."""
        return dirs.resolve_config_dir()

    @staticmethod
    def repo_root() -> Path | None:  # None: cwd is outside any repo.
        """Return the absolute root of the repo cwd is in, the key its choice uses."""
        return dirs.find_repo_root()

    @staticmethod
    def writable() -> Path:
        """Return the per-repo config dir a setting write from cwd lands in."""
        return dirs.writable_config_dir()
