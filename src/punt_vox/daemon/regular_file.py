"""Open a file the daemon was given by name, only if it is a regular file."""

from __future__ import annotations

import errno
import os
import stat
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path
    from typing import BinaryIO

__all__ = ["open_regular_file"]


def open_regular_file(path: Path) -> BinaryIO:
    """Open *path* for reading only if it is a regular file, without ever waiting.

    A path can be swapped after a caller checked it. A link is not followed, and a
    named pipe does not hold the open until a writer comes: the type is checked on
    the opened descriptor.

    Raises:
        OSError: If the file cannot be opened, is a symlink or is not regular.
    """

    def opener(name: str, flags: int) -> int:
        fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(errno.EINVAL, "not a regular file", name)
        except BaseException:
            os.close(fd)
            raise
        return fd

    return open(path, "rb", opener=opener)
