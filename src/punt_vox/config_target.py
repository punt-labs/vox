"""Prepare a settings write in a Git checkout."""

from __future__ import annotations

import errno
from pathlib import Path
from typing import Self, final

from punt_vox.config_seed import InheritedConfig
from punt_vox.config_values import ConfigValues
from punt_vox.global_personal_seed import GlobalPersonalSeed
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
        self._seed_new(found, own)
        return own

    def _seed_new(self, found: Path | None, own: Path) -> None:
        """Seed the new config at *own* from what the reader was using."""
        InheritedConfig(found).seed(self._root, own)
        if found is None:
            # The reader was using the global settings; keep them in effect.
            GlobalPersonalSeed(_global_config_dir()).apply(self._root, own)

    def _check_contained(self, *paths: Path) -> None:
        """Reject paths that resolve outside the checkout, even if absent."""
        for path in paths:
            if not path.resolve().is_relative_to(self._root):
                msg = "Vox config destination is outside the Git checkout"
                raise PermissionError(errno.EPERM, msg, path)
