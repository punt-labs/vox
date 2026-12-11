"""Prepare a settings write in a Git checkout."""

from __future__ import annotations

import errno
from pathlib import Path
from typing import Self, final

from punt_vox.config_seed import InheritedConfig
from punt_vox.config_values import ConfigValues
from punt_vox.paths import config_dir as _global_config_dir

__all__ = ["CONFIG_PATHS", "DEFAULT_CONFIG_DIR", "RepoConfigTarget"]

DEFAULT_CONFIG_DIR = ConfigValues.CONFIG_DIR
CONFIG_PATHS = (DEFAULT_CONFIG_DIR / "vox.md", DEFAULT_CONFIG_DIR / "vox.local.md")
_LOCK_DIR = Path(".punt-labs/local/vox")


@final
class RepoConfigTarget:
    """A checkout's own settings directory, or the destination for a new one."""

    __slots__ = ("_root",)
    _root: Path

    def __new__(cls, root: Path) -> Self:
        """Bind a resolved Git root."""
        self = super().__new__(cls)
        self._root = root
        return self

    def prepare(self, found: Path | None) -> Path:
        """Reuse the config at *found* if local, otherwise prepare a new one.

        Raises:
            PermissionError: The destination resolves outside the checkout.
        """
        if found is not None and found.is_relative_to(self._root):
            # Every write asks git again whether the local state is ignored:
            # an earlier write may have been unable to ask, and a hook may
            # have created the file since without asking at all.
            if found.resolve() == found:
                self._check_contained(found.parent.parent / _LOCK_DIR)
                InheritedConfig(None).seed(self._root, found)
            return found
        paths = (DEFAULT_CONFIG_DIR, *CONFIG_PATHS, _LOCK_DIR)
        self._check_contained(*(self._root / path for path in paths))
        own = self._root / DEFAULT_CONFIG_DIR
        self._inherited(found, own).seed(self._root, own)
        return own

    @staticmethod
    def _inherited(found: Path | None, own: Path) -> InheritedConfig:
        """Return what a new config at *own* is seeded from.

        With no config above the repo, the reader was using the global
        settings, so the new ``vox.local.md`` starts from the global one:
        otherwise the first write would shadow a personal provider or voice
        that only the global ``vox.local.md`` holds.
        """
        if found is not None:
            return InheritedConfig(found)
        global_dir = _global_config_dir()
        has_personal = (global_dir / "vox.local.md").is_file()
        if not has_personal or global_dir.resolve() == own.resolve():
            return InheritedConfig(None)
        return InheritedConfig(global_dir, ("vox.local.md",))

    def _check_contained(self, *paths: Path) -> None:
        """Reject paths that resolve outside the checkout, even if absent."""
        for path in paths:
            if not path.resolve().is_relative_to(self._root):
                msg = "Vox config destination is outside the Git checkout"
                raise PermissionError(errno.EPERM, msg, path)
