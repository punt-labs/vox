"""Vox config as seen from a working directory, resolved at each access."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core import dirs
from punt_vox.core.config import ConfigStore

if TYPE_CHECKING:
    from punt_vox.core.types.vox_config import VoxConfig

__all__ = ["RepoConfig"]


@final
class RepoConfig:
    """Read config where reads from the working directory resolve.

    Reads follow :func:`~punt_vox.core.dirs.resolve_config_dir`, so a nested repo with
    no config of its own sees its workspace's, and outside any repo the global
    one. Resolving on every call means a long-lived holder (the panel) reads the
    repo's own copy as soon as a write creates one.
    """

    __slots__ = ("_durable_only",)

    _durable_only: bool

    def __new__(cls, *, durable_only: bool = False) -> Self:
        """Resolve from the working directory at each access."""
        self = super().__new__(cls)
        self._durable_only = durable_only
        return self

    def read(self) -> VoxConfig:
        """Return the config this directory reads."""
        return ConfigStore(
            dirs.resolve_config_dir(), durable_only=self._durable_only
        ).read()

    def read_reporting(self) -> tuple[VoxConfig, str | None]:
        """Return the config and the file and cause of a settings file read as empty."""
        return ConfigStore.read_reporting(
            dirs.resolve_config_dir(), durable_only=self._durable_only
        )
