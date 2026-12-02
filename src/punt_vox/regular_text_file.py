"""A text file vox creates, reads and replaces only as a regular file."""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import tempfile
from pathlib import Path
from typing import Self, final

__all__ = ["RegularTextFile"]

_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
# Non-blocking, so opening a named pipe returns at once instead of waiting for
# a writer; the descriptor's type is checked before anything is read from it.
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


@final
class RegularTextFile:
    """A file that must stay where it is: never a symlink, never a link's target.

    A git ignore file belongs to the repository that holds it.  A symlink at
    its path would send vox's read or write to a file somewhere else, so every
    step here refuses one, and no step can be led through one planted between
    two others: the opens do not follow links, and the replace renames over
    the path itself.
    """

    __slots__ = ("_path",)

    _path: Path

    def __new__(cls, path: Path) -> Self:
        """Bind the file's own *path*."""
        self = super().__new__(cls)
        self._path = path
        return self

    @property
    def path(self) -> Path:
        """The path the file is created, read and replaced at."""
        return self._path

    def read(self) -> str:
        """Return the file's text verbatim, or ``""`` when there is no file.

        Reading creates nothing: a file appears only when there is text to
        put in it.  An existing file, read-only or not, is opened for reading
        and otherwise left alone.

        Raises:
            ValueError: A symlink is at the path, or something that is not a
                regular file: a directory, a named pipe, a device.
            UnicodeDecodeError: The file is not UTF-8 text.  The reason names
                the file, which the codec's own message omits.
        """
        try:
            opened = os.open(self._path, _READ)
        except FileNotFoundError:
            return ""
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise self._is_a_symlink() from exc
            # A socket cannot be opened at all, so it never reaches the check below.
            self._require_regular(os.lstat(self._path))
            raise
        try:
            self._require_regular(os.fstat(opened))
            file = os.fdopen(opened, encoding="utf-8", newline="")
        except BaseException:
            # fdopen takes the descriptor only when it succeeds.
            os.close(opened)
            raise
        try:
            with file:
                return file.read()
        except UnicodeDecodeError as exc:
            reason = f"{exc.reason}; {self._path} is not valid UTF-8"
            raise UnicodeDecodeError(
                exc.encoding, exc.object, exc.start, exc.end, reason
            ) from exc

    def replace(self, text: str) -> None:
        """Replace the file's text atomically, keeping its mode.

        A missing file is created first, with the mode the umask gives any new
        file, and removed again if the write then fails.  The text goes to a
        temporary sibling that is renamed over the path, so an interrupted
        write leaves the old file whole and a read-only file is replaced
        without being opened for writing.  The rename lands on the path
        itself: a link planted there is not written through.

        Raises:
            ValueError: A symlink is at the path, or something that is not a
                regular file.
        """
        created = self._created()
        try:
            self._swap_in(text)
        except BaseException:
            # Remove only the file this call made.  Another writer may have put
            # its own file at the path since; that one is not ours to delete.
            with contextlib.suppress(OSError):
                found = os.lstat(self._path)
                if (found.st_dev, found.st_ino) == created:
                    self._path.unlink()
            raise

    def _created(self) -> tuple[int, ...]:
        """Create the file if it is missing; return the new file's identity.

        The identity is its device and inode, or ``()`` when the file was
        already there and nothing was created.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        try:
            # An exclusive create never follows a link, dangling or not.
            opened = os.open(self._path, _CREATE, 0o666)
        except FileExistsError:
            return ()
        try:
            made = os.fstat(opened)
        finally:
            os.close(opened)
        return (made.st_dev, made.st_ino)

    def _swap_in(self, text: str) -> None:
        """Write *text* beside the file and rename it over the file's own path."""
        found = os.lstat(self._path)
        if stat.S_ISLNK(found.st_mode):
            raise self._is_a_symlink()
        self._require_regular(found)
        fd, name = tempfile.mkstemp(
            dir=self._path.parent, prefix=f".{self._path.name}.", suffix=".tmp"
        )
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            temporary.chmod(stat.S_IMODE(found.st_mode))
            temporary.replace(self._path)
        except BaseException:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise

    def _require_regular(self, found: os.stat_result) -> None:
        """Refuse a directory, pipe, socket or device standing where the file goes."""
        if not stat.S_ISREG(found.st_mode):
            msg = f"{self._path} is not a regular file; vox won't read or edit it"
            raise ValueError(msg)

    def _is_a_symlink(self) -> ValueError:
        return ValueError(f"{self._path} is a symlink; vox won't read or edit it")
