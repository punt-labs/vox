"""Vox config as seen from a working directory, resolved at each access."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox import dirs
from punt_vox.config import ConfigStore

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.config import VoxConfig

__all__ = ["CommandStore", "RepoConfig"]


class CommandStore(Protocol):
    """The config reads and writes the command layer makes."""

    def read(self) -> VoxConfig:
        """Return every config field."""
        ...

    def write_field(
        self,
        key: str,
        value: str,
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        """Write one field."""
        ...

    def write_fields(
        self,
        updates: dict[str, str],
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        """Write several fields in one write."""
        ...


@final
class RepoConfig:
    """Read config where reads resolve; write it where writes land.

    Reads follow :func:`~punt_vox.dirs.resolve_config_dir`, so a nested repo with
    no config of its own sees its workspace's, and outside any repo the global
    one.  Writes follow
    :func:`~punt_vox.dirs.writable_config_dir`, which gives that repo its own
    seeded copy only when a write actually happens.  Resolving on every call
    means a holder that outlives a write (the panel) reads the new copy next.
    """

    __slots__ = ("_durable_only", "_strict")

    _durable_only: bool
    _strict: bool

    def __new__(cls, *, durable_only: bool = False, strict: bool = False) -> Self:
        """Resolve from the working directory at each access.

        A *strict* reader raises for a ``vox.md`` or this tree's ``vox.local.md``
        that exists and cannot be read, where the default one reads it as
        empty; a command that acts on what it reads must not mistake an
        unreadable file for the defaults.  A strict writer reads first, so no
        write lands beside an unreadable file.
        """
        self = super().__new__(cls)
        self._durable_only = durable_only
        self._strict = strict
        return self

    def read(self) -> VoxConfig:
        """Return the config this directory reads."""
        return self._store(dirs.resolve_config_dir()).read(strict=self._strict)

    def read_what_a_write_starts_from(self) -> None:
        """Raise if the settings a write here would start from cannot be read.

        That is the config found at or above this directory, which a first
        write copies into the repo.  With none, there is nothing to read: the
        per-user global directory is never copied, so its files cannot block.
        """
        ConfigStore.refuse_unreadable(dirs.find_config_dir())

    def read_reporting(self) -> tuple[VoxConfig, str | None]:
        """Return the config and the file and cause of a settings file read as empty."""
        return ConfigStore.read_reporting(
            dirs.resolve_config_dir(),
            strict=self._strict,
            durable_only=self._durable_only,
        )

    def write_field(
        self,
        key: str,
        value: str,
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        """Write one field where a write from this directory lands."""
        self._read_before_write()
        self._writable().write_field(key, value, check=check)

    def write_fields(
        self,
        updates: dict[str, str],
        *,
        check: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        """Write *updates* in one write where a write from this directory lands."""
        self._read_before_write()
        self._writable().write_fields(updates, check=check)

    def _read_before_write(self) -> None:
        """Refuse first: a strict writer reads only what its write starts from."""
        ConfigStore.refuse_unreadable(dirs.find_config_dir(), strict=self._strict)

    def _writable(self) -> ConfigStore:
        return self._store(dirs.writable_config_dir())

    def _store(self, config_dir: Path) -> ConfigStore:
        return ConfigStore(config_dir, durable_only=self._durable_only)
