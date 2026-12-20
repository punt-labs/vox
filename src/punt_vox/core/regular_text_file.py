"""A text file vox creates, reads and replaces only as a regular file."""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
import stat
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.pinned_directory import PinnedDirectory

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = ["RegularTextFile"]

_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
# Non-blocking, so opening a named pipe returns at once instead of waiting for
# a writer; the descriptor's type is checked before anything is read from it.
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


@final
class RegularTextFile:
    """A file that must stay where it is: never a symlink, never a link's target.

    A git ignore file belongs to the repository that holds it.  A symlink at
    its path would send vox's read or write to a file somewhere else, so every
    step here refuses one, and no step can be led through one planted between
    two others: the opens do not follow links, and the replace renames over
    the path itself.

    Every step addresses the file by its name inside its directory, opened once
    without following a link (:class:`~punt_vox.core.pinned_directory.PinnedDirectory`),
    so a directory swapped for a link after a check is never written through.
    """

    __slots__ = ("_path", "_root")

    _path: Path
    # The trusted directory the file's own is reached from, one name at a time.
    _root: Path

    def __new__(cls, path: Path, root: Path | None = None) -> Self:
        """Bind the file's own *path*, and the *root* its directory is reached from.

        Every directory from *root* down to the file's is opened without
        following a link, so one swapped for a link after *root* was chosen is
        refused. The default root is the directory above the file's, which
        leaves only the file's own directory pinned and resolves the rest.
        """
        self = super().__new__(cls)
        self._path = path
        self._root = path.parent.parent if root is None else root
        return self

    @property
    def path(self) -> Path:
        """The path the file is created, read and replaced at."""
        return self._path

    @contextlib.contextmanager
    def _directory(self, *, create: bool) -> Generator[PinnedDirectory]:
        """Yield the file's directory, opened once and never through a link.

        The root is resolved, as the OS does for any path; every directory below
        it, down to the file's own, is opened without following a link, so one
        planted there is refused.
        """
        parts = self._path.parent.relative_to(self._root).parts
        with PinnedDirectory.walked(
            self._root.resolve(), parts, create=create
        ) as directory:
            yield directory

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
            with self._directory(create=False) as directory:
                return self._read_in(directory, self._path.name)
        except FileNotFoundError:
            return ""

    def _read_in(self, directory: PinnedDirectory, name: str) -> str:
        """Return the text of *name* in *directory*; ``""`` if it is absent."""
        try:
            opened = os.open(name, _READ, dir_fd=directory.fd)
        except FileNotFoundError:
            return ""
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise self._is_a_symlink() from exc
            # A socket cannot be opened at all, so it never reaches the check below.
            self._require_regular(os.lstat(name, dir_fd=directory.fd))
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

    def remove(self) -> None:
        """Delete the file; an absent one, or an absent directory, is a no-op.

        Raises:
            ValueError: A symlink is where the file's directory should be.
        """
        with (
            contextlib.suppress(FileNotFoundError),
            self._directory(create=False) as directory,
        ):
            directory.unlink(self._path.name)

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
        with self._directory(create=True) as directory:
            created = self._created(directory)
            try:
                self._swap_in(directory, text)
            except BaseException:
                # Remove only the file this call made.  Another writer may have
                # put its own file at the path since; that one is not ours to
                # delete.
                with contextlib.suppress(OSError):
                    found = os.lstat(self._path.name, dir_fd=directory.fd)
                    if (found.st_dev, found.st_ino) == created:
                        os.unlink(self._path.name, dir_fd=directory.fd)
                raise

    def _created(self, directory: PinnedDirectory) -> tuple[int, ...]:
        """Create the file if it is missing; return the new file's identity.

        The identity is its device and inode, or ``()`` when the file was
        already there and nothing was created.
        """
        try:
            # An exclusive create never follows a link, dangling or not.
            opened = os.open(self._path.name, _CREATE, 0o666, dir_fd=directory.fd)
        except FileExistsError:
            return ()
        try:
            made = os.fstat(opened)
        finally:
            os.close(opened)
        return (made.st_dev, made.st_ino)

    def _swap_in(self, directory: PinnedDirectory, text: str) -> None:
        """Write *text* beside the file and rename it over the file's own name."""
        name = self._path.name
        found = os.lstat(name, dir_fd=directory.fd)
        if stat.S_ISLNK(found.st_mode):
            raise self._is_a_symlink()
        self._require_regular(found)
        temporary = f".{name}.{secrets.token_hex(8)}.tmp"
        fd = os.open(temporary, _CREATE, 0o600, dir_fd=directory.fd)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
                os.fchmod(file.fileno(), stat.S_IMODE(found.st_mode))
            os.replace(
                temporary, name, src_dir_fd=directory.fd, dst_dir_fd=directory.fd
            )
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary, dir_fd=directory.fd)
            raise

    def _require_regular(self, found: os.stat_result) -> None:
        """Refuse a directory, pipe, socket or device standing where the file goes."""
        if not stat.S_ISREG(found.st_mode):
            msg = f"{self._path} is not a regular file; vox won't read or edit it"
            raise ValueError(msg)

    def _is_a_symlink(self) -> ValueError:
        return ValueError(f"{self._path} is a symlink; vox won't read or edit it")
