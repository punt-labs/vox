"""The UTF-8 text of one Vox config file."""

from __future__ import annotations

import errno
import os
import stat
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.config_unreadable_error import ConfigUnreadableError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ["ConfigEncodingError", "ConfigText"]


@final
class ConfigEncodingError(UnicodeDecodeError):
    """A Vox config cannot be decoded as UTF-8."""

    __slots__ = ("_path",)

    _path: Path

    def __new__(cls, path: Path, error: UnicodeDecodeError, /) -> Self:
        """Bind the path and initialize the built-in decoder fields."""
        self = super().__new__(cls)
        UnicodeDecodeError.__init__(
            self, error.encoding, error.object, error.start, error.end, error.reason
        )
        self._path = path
        return self

    # Accept the constructor arguments without reinitializing the codec fields.
    __init__: Callable[..., None] = Exception.__init__

    @property
    def path(self) -> Path:
        """Return the affected config file."""
        return self._path

    @property
    def summary(self) -> str:
        """Return the one-line refusal: the file, then why."""
        return f"{self._path} is not valid UTF-8"


@final
class ConfigText:
    """Read and atomically replace config text without changing its line endings."""

    __slots__ = ("_path",)

    _path: Path

    def __new__(cls, path: Path) -> Self:
        """Bind a config path without accessing the file."""
        self = super().__new__(cls)
        self._path = path
        return self

    @property
    def path(self) -> Path:
        """Return the path to the config text."""
        return self._path

    def exists(self) -> bool:
        """Distinguish a missing file from a failed lookup, even on Python 3.14."""
        try:
            self._path.stat()
        except (FileNotFoundError, NotADirectoryError):
            return False
        return True

    def read(self) -> str | None:
        """Read UTF-8 text, returning None only for an absent file.

        Raises:
            ConfigUnreadableError: If the file exists but cannot be opened or
                read, or is not a regular file.
            ConfigEncodingError: If the file is not UTF-8.
        """
        try:
            return self._read_file()
        except UnicodeDecodeError as exc:
            raise ConfigEncodingError(self._path, exc) from exc

    def _read_file(self) -> str | None:
        """Read the file, naming it in any OS failure that is not its absence."""
        try:
            if (fd := self._open()) is None:
                return None
            return self._read_regular(fd)
        except OSError as exc:
            raise ConfigUnreadableError(
                exc.errno, exc.strerror, str(self._path)
            ) from exc

    def _open(self) -> int | None:
        """Open the file for reading, or None when it is absent."""
        try:
            return os.open(self._path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError:
            return None

    @staticmethod
    def _read_regular(fd: int) -> str:
        """Read the open descriptor *fd*, refusing anything but a regular file.

        Opened without blocking and checked on the raw descriptor, so a pipe
        put in the file's place is refused rather than waited on, and a
        directory never reaches ``fdopen``.  *fd* is closed on every path.
        """
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(errno.EINVAL, "not a regular file")
            handle = os.fdopen(fd, encoding="utf-8", newline="")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            return handle.read()

    def replace(self, text: str) -> None:
        """Land all or none of the text, respecting existing permissions or umask."""
        if self._path.exists():
            # O_NONBLOCK: a pipe swapped in fails with ENXIO instead of blocking.
            flags = os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC
            os.close(os.open(self._path, flags))
            AtomicFile(self._path).replace(text)
            return
        # A new file lands with the current umask, so the caller controls privacy.
        umask = os.umask(0)
        os.umask(umask)
        AtomicFile(self._path).replace(text, mode=0o666 & ~umask)
