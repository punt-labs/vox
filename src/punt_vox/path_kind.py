"""Classify what a path is, raising for any failure that is not plain absence."""

from __future__ import annotations

import errno
import stat
from enum import Enum, unique
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["PathKind"]


@unique
class PathKind(Enum):
    """What stands at a path: a file, a directory, a broken link, or nothing.

    ``Path.is_file`` answers False for a directory it cannot search on some
    Python versions and raises on others, so a permission failure can read as
    absence. :meth:`of` calls ``os.stat`` itself and lets every error but
    absence through.
    """

    ABSENT = "absent"
    FILE = "file"
    DIRECTORY = "directory"
    DANGLING_LINK = "dangling link"
    OTHER = "other"

    @classmethod
    def of(cls, path: Path) -> PathKind:
        """Return what stands at *path*, following a link to its target.

        Raises:
            OSError: *path* cannot be examined for any reason but being absent
                or a link that leads nowhere (an unsearchable parent, say).
        """
        try:
            mode = path.stat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            return cls._missing(path)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return cls.DANGLING_LINK
            raise
        if stat.S_ISREG(mode):
            return cls.FILE
        return cls.DIRECTORY if stat.S_ISDIR(mode) else cls.OTHER

    @classmethod
    def _missing(cls, path: Path) -> PathKind:
        """Tell a link whose target is gone from a path with nothing at it."""
        try:
            path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            return cls.ABSENT
        return cls.DANGLING_LINK
