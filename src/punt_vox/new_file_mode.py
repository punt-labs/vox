"""The permission bits a file vox creates gets, by whether it is personal or shared."""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import ClassVar, final

__all__ = ["NewFileMode"]


@final
class NewFileMode:
    """Decide the mode of a new file from its path, never from the umask.

    A shared file (``CLAUDE.md``, ``.claude/settings.json``) is committed and
    read by everyone who clones, so it is created 0644. A personal file
    (``CLAUDE.local.md``, ``settings.local.json``, anything under
    ``.punt-labs/local/``) stays with its owner, so it is created 0600 and a
    user's strict umask is not widened. The umask is not read: reading it
    means setting it, and a file another thread made in that moment would be
    world writable.
    """

    __slots__ = ()

    SHARED: ClassVar[int] = 0o644
    PERSONAL: ClassVar[int] = 0o600

    @classmethod
    def for_path(cls, path: Path) -> int:
        """Return the mode a new file at *path* is created with."""
        return cls.PERSONAL if cls._is_personal(path) else cls.SHARED

    @staticmethod
    def _is_personal(path: Path) -> bool:
        """Return whether *path* names a gitignored, per-user file."""
        if ".local." in path.name:
            return True
        parts = path.parts
        return any(
            parent == ".punt-labs" and child == "local"
            for parent, child in pairwise(parts)
        )
