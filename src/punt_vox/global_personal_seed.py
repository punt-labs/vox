"""Seed a repo's first ``vox.local.md`` with the user's global personal settings."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Self, final

from punt_vox.config_values import ConfigValues
from punt_vox.frontmatter import Frontmatter
from punt_vox.personal_target_guard import PersonalTargetGuard
from punt_vox.rooted_git import GitError

__all__ = ["GlobalPersonalSeed"]

logger = logging.getLogger(__name__)

_LOCAL_FILENAME = "vox.local.md"
_PRIVATE_MODE = 0o600


@final
class GlobalPersonalSeed:
    """The personal preferences in the global ``vox.local.md``.

    A repo with no config of its own reads the global settings.  Creating its
    first ``vox.local.md`` would shadow them, so this copies the personal
    preference keys (never free-form text such as mood notes) into the new
    file, but only once git is confirmed to ignore that file: a private
    setting must never land in a commit.  Every failure here skips the seed
    and leaves the caller's write to proceed.
    """

    __slots__ = ("_global",)

    _global: Path

    def __new__(cls, global_dir: Path) -> Self:
        """Bind the per-user global config directory."""
        self = super().__new__(cls)
        self._global = global_dir
        return self

    def apply(self, checkout: Path, own: Path) -> None:
        """Create *own*'s ``vox.local.md`` from the global one, when it is safe."""
        local = own / _LOCAL_FILENAME
        if self._global.resolve() == own.resolve():
            return
        if not (fields := self._personal()):
            return
        if not self._is_confirmed_ignored(checkout, local):
            ConfigValues.warn_once(
                local,
                "seed-unignored",
                "Not seeding %s from global settings: git ignoring it is unconfirmed",
                local,
            )
            return
        try:
            self._create(local, fields)
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning("Not seeding %s from global settings: %s", local, exc)

    def _personal(self) -> dict[str, str]:
        """Return the global file's valid personal fields; none if unreadable."""
        source = Frontmatter(self._global / _LOCAL_FILENAME)
        try:
            fields = source.read_snapshot()
        except (OSError, UnicodeDecodeError) as exc:
            ConfigValues.warn_once(
                source.path,
                "seed-unreadable",
                "Global config unreadable, not seeding from it: %s (%s)",
                source.path,
                exc,
            )
            return {}
        return ConfigValues.valid(fields, ConfigValues.PERSONAL_KEYS, source.path)

    @staticmethod
    def _is_confirmed_ignored(checkout: Path, local: Path) -> bool:
        """Return whether git says *local* is ignored; any doubt is no."""
        try:
            return PersonalTargetGuard(checkout).is_ignored(local)
        except (GitError, OSError, ValueError):
            return False

    @staticmethod
    def _create(local: Path, fields: dict[str, str]) -> None:
        """Create *local* at 0600 and write *fields*; an existing file is kept."""
        local.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.close(
                os.open(local, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _PRIVATE_MODE)
            )
        except FileExistsError:
            return
        Frontmatter(local).write_fields(fields)
