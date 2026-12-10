"""Read and replace files in one directory opened without following a symlink."""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
import shutil
import stat
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

__all__ = ["PinnedDirectory"]


@final
class PinnedDirectory:
    """A directory held by file descriptor for a whole read-modify-write.

    A path check followed by a later path lookup leaves a window: whoever can
    rename the directory can swap in a symlink after the check and have the
    write land wherever it points. Opening the directory once with
    ``O_NOFOLLOW`` and addressing every member through that descriptor
    (``dir_fd``) closes it -- a rename after the open moves the directory the
    descriptor still names, and a member that is (or becomes) a symlink is
    refused rather than followed.
    """

    __slots__ = ("_fd", "_path")

    _fd: int
    _path: Path

    # ``O_PATH`` holds a directory for lookups by name without the right to read
    # it, so a directory the user may enter and write but not list still opens;
    # where the system has none, a readable directory is all that opens.
    _DIR_FLAGS = (
        getattr(os, "O_PATH", os.O_RDONLY)
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
        | os.O_CLOEXEC
    )
    # O_NONBLOCK so a FIFO planted at the name cannot hang the open; it is then
    # refused by the regular-file check.
    _READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    _TEMP_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC

    def __new__(cls, fd: int, path: Path) -> Self:
        """Create a pinned directory."""
        self = super().__new__(cls)
        self._fd = fd
        self._path = path
        return self

    @classmethod
    @contextlib.contextmanager
    def opened(cls, path: Path, *, create: bool = True) -> Generator[Self]:
        """Open *path* without following a symlink, creating it first if *create*.

        Raise ``ValueError`` when *path* is a symlink, and ``FileNotFoundError``
        when it is absent and *create* is false.
        """
        if create:
            path.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, cls._DIR_FLAGS)
        except OSError as exc:
            cls._refuse_symlink(path, exc)
            raise
        try:
            yield cls(fd, path)
        finally:
            os.close(fd)

    @classmethod
    @contextlib.contextmanager
    def walked(
        cls, base: Path, parts: tuple[str, ...] = (), *, create: bool = True
    ) -> Generator[Self]:
        """Open *base*, then each of *parts* below it, none followed.

        *base* is a resolved directory the caller trusts (the repository root):
        it is opened by path, once, and every component below it through its
        parent's descriptor with ``O_NOFOLLOW``. A component swapped for a
        symlink after the caller decided on it is refused rather than entered.
        Absent components are created, as ``mkdir -p`` would, when *create*.

        Raises:
            ValueError: If *base* is relative, or a component is a symlink.
            FileNotFoundError: If a component is absent and *create* is false.
        """
        if not base.is_absolute():
            msg = f"{base}: a walked directory must be an absolute path"
            raise ValueError(msg)
        with (
            cls.opened(base, create=create) as root,
            root.below(parts, create=create) as directory,
        ):
            yield directory

    @contextlib.contextmanager
    def below(self, parts: tuple[str, ...], *, create: bool = True) -> Generator[Self]:
        """Yield the directory *parts* below this one, each opened without a link.

        Raises:
            ValueError: If a component is a symlink.
            FileNotFoundError: If a component is absent and *create* is false.
        """
        fd = os.dup(self._fd)
        path = self._path
        try:
            for part in parts:
                path = path / part
                child = self._descend(fd, part, path, create=create)
                os.close(fd)
                fd = child
            yield type(self)(fd, path)
        finally:
            os.close(fd)

    @classmethod
    def _descend(cls, parent: int, name: str, path: Path, *, create: bool) -> int:
        """Return a descriptor for directory *name* in *parent*, left open.

        An absent directory is created first when *create*. A directory made
        by a racing writer between the failed open and the ``mkdir`` is opened
        the same way, never followed.
        """
        try:
            return cls._open_or_make(parent, name, create=create)
        except OSError as exc:
            cls._refuse_symlink(path, exc)
            raise

    @classmethod
    def _open_or_make(cls, parent: int, name: str, *, create: bool) -> int:
        """Open directory *name* in *parent*, making it first when *create*."""
        try:
            return os.open(name, cls._DIR_FLAGS, dir_fd=parent)
        except FileNotFoundError:
            if not create:
                raise
        with contextlib.suppress(FileExistsError):
            os.mkdir(name, 0o777, dir_fd=parent)
        return os.open(name, cls._DIR_FLAGS, dir_fd=parent)

    @property
    def identity(self) -> tuple[int, int]:
        """Return the directory's device and inode, which a rename does not change."""
        st = os.fstat(self._fd)
        return (st.st_dev, st.st_ino)

    @staticmethod
    def identity_at(path: Path) -> tuple[int, int] | None:
        """Return the device and inode of what *path* names, ``None`` if nothing."""
        try:
            st = path.stat()
        except OSError:
            return None
        return (st.st_dev, st.st_ino)

    def claimed_by(
        self, name: str, owned: tuple[Path, ...], *, root: tuple[int, int]
    ) -> Path | None:
        """Return the first of *owned* that member *name* is, or this directory lies in.

        Each is compared by device and inode. The member is looked up here by
        the descriptor, without following a link, and the directory is climbed
        through its own ``..`` up to *root*, the identity of the pinned
        repository root the write is reached from. No path a swap could have
        changed is read, apart from the *owned* paths themselves. ``None`` when
        none of them is claimed.

        Raises:
            ValueError: If the climb cannot reach *root*, because a directory on
                the way cannot be searched or the filesystem root comes first.
        """
        kind = type(self)
        lineage = {
            kind._member_identity(self._fd, name),
            *kind._ancestors(self._fd, root),
        }
        lineage.discard(None)
        return next((path for path in owned if kind.identity_at(path) in lineage), None)

    @staticmethod
    def _member_identity(fd: int, name: str) -> tuple[int, int] | None:
        """Return the identity of *name* in directory *fd*, ``None`` if absent."""
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        return (st.st_dev, st.st_ino)

    @classmethod
    def _ancestors(
        cls, start: int, root: tuple[int, int]
    ) -> Generator[tuple[int, int]]:
        """Yield directory *start*'s identity, then each parent's up to *root*.

        Raises:
            ValueError: If *root* is not reached: the filesystem root comes
                first, or a directory on the way cannot be searched.
        """
        fd = os.dup(start)
        previous = None
        try:
            while True:
                st = os.fstat(fd)
                here = (st.st_dev, st.st_ino)
                yield here
                if here == root:  # verified: the climb stops at the pinned root
                    return
                cls._refuse_stalled(here, previous)
                previous = here
                parent = cls._parent(fd)
                os.close(fd)
                fd = parent
        finally:
            os.close(fd)

    @staticmethod
    def _refuse_stalled(
        here: tuple[int, int], previous: tuple[int, int] | None
    ) -> None:
        """Raise ``ValueError`` when the climb stood still: the filesystem root."""
        # The filesystem root is its own parent, so reaching it without
        # meeting the pinned root means the write is not below that root.
        if here == previous:
            msg = (
                "the write's directory is not below the pinned root; refusing to write"
            )
            raise ValueError(msg)

    @classmethod
    def _parent(cls, fd: int) -> int:
        """Return a descriptor for the parent of directory *fd*, left open.

        Raises:
            ValueError: If the parent cannot be entered, so the ancestry cannot
                be verified up to the pinned root.
        """
        try:
            return os.open("..", cls._DIR_FLAGS, dir_fd=fd)
        except PermissionError as exc:
            msg = (
                "a directory above the write cannot be searched, so its ancestry "
                "cannot be verified; refusing to write"
            )
            raise ValueError(msg) from exc

    @property
    def fd(self) -> int:
        """Return the directory's file descriptor, valid inside :meth:`opened`."""
        return self._fd

    def read_text(self, name: str) -> str:
        """Return member *name* decoded as UTF-8, or ``""`` when it does not exist.

        Raise ``ValueError`` when the member is a symlink or not a regular file;
        a non-UTF-8 file raises ``UnicodeDecodeError``.

        Raises:
            ValueError: If the member is a symlink or is not a regular file.
            UnicodeDecodeError: If the member is not valid UTF-8.
            OSError: If the member cannot be opened or read.
        """
        try:
            fd = os.open(name, self._READ_FLAGS, dir_fd=self._fd)
        except FileNotFoundError:
            return ""
        except OSError as exc:
            self._refuse_symlink(self._path / name, exc)
            raise
        with os.fdopen(fd, "rb") as handle:
            self._require_regular(name, os.fstat(handle.fileno()).st_mode)
            return handle.read().decode("utf-8")

    def replace_text(self, name: str, text: str, *, new_file_mode: int) -> None:
        """Atomically replace member *name* with *text*, keeping its mode.

        The temp file is created inside the pinned directory and renamed over
        *name* relative to the same descriptor, so both land in it. The temp is
        private (0600) while it is written. It then takes the member's own mode,
        or *new_file_mode* for a new file whatever the umask: the caller says
        whether the file is personal or shared (:class:`NewFileMode`), and the
        umask is never read, because reading it means setting it, and a file
        another thread made in that moment would be world writable.

        Raises:
            ValueError: If an existing member is a symlink or is not a regular file.
            OSError: If the replacement cannot be written or installed.
        """
        mode = self._existing_mode(name, new_file_mode)
        temp = f".{name}.{secrets.token_hex(8)}.tmp"
        fd = os.open(temp, self._TEMP_FLAGS, 0o600, dir_fd=self._fd)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(text.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
                os.fchmod(handle.fileno(), mode)
            os.replace(temp, name, src_dir_fd=self._fd, dst_dir_fd=self._fd)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temp, dir_fd=self._fd)
            raise

    def _existing_mode(self, name: str, new_file_mode: int) -> int:
        """Return regular member *name*'s permission bits, else *new_file_mode*."""
        try:
            st = os.stat(name, dir_fd=self._fd, follow_symlinks=False)
        except FileNotFoundError:
            return new_file_mode
        self._require_regular(name, st.st_mode)
        return stat.S_IMODE(st.st_mode)

    def unlink(self, name: str) -> None:
        """Remove member *name* of this directory; an absent one is a no-op.

        The name is relative to the descriptor, so a link planted in an ancestor
        after the directory was opened is never followed. A symlink member is
        itself removed, not what it points at.
        """
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name, dir_fd=self._fd)

    def names(self) -> tuple[str, ...]:
        """Return the names of this directory's members.

        Listing needs a readable descriptor, which the ``O_PATH`` one is not, so
        the same directory is reopened through it.
        """
        listing = os.open(
            ".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=self._fd
        )
        try:
            with os.scandir(listing) as entries:
                return tuple(entry.name for entry in entries)
        finally:
            os.close(listing)

    def discard(self, name: str) -> None:
        """Remove member *name*, with its contents when it is a real directory.

        A symlink member is unlinked, never followed.
        """
        try:
            st = os.stat(name, dir_fd=self._fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        if stat.S_ISDIR(st.st_mode):
            shutil.rmtree(name, dir_fd=self._fd)
        else:
            os.unlink(name, dir_fd=self._fd)

    def discard_directory(self, name: str) -> None:
        """Remove directory *name* and everything in it, never through a link.

        Raises:
            ValueError: If *name* is a symlink.
        """
        try:
            st = os.stat(name, dir_fd=self._fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(st.st_mode):
            msg = f"{self._path / name} is a symlink; refusing to follow it"
            raise ValueError(msg)
        shutil.rmtree(name, dir_fd=self._fd)

    def _require_regular(self, name: str, mode: int) -> None:
        """Raise ``ValueError`` unless *mode* describes a regular file."""
        if stat.S_ISLNK(mode):
            msg = f"{self._path / name}: refusing a symlinked file"
            raise ValueError(msg)
        if not stat.S_ISREG(mode):
            msg = f"{self._path / name}: not a regular file"
            raise ValueError(msg)

    @staticmethod
    def _refuse_symlink(path: Path, exc: OSError) -> None:
        """Raise ``ValueError`` when *exc* is an ``O_NOFOLLOW`` open hitting a symlink.

        A symlink fails with ``ELOOP`` (``EMLINK`` on FreeBSD), or ``ENOTDIR``
        when Linux combines ``O_NOFOLLOW`` with ``O_DIRECTORY``; any other
        error returns so the caller re-raises it unchanged.
        """
        if exc.errno in {errno.ELOOP, errno.EMLINK, errno.ENOTDIR}:
            # Say which it is: ENOTDIR is also what a plain file in the way gives.
            what = (
                "a symlink; refusing to follow it"
                if path.is_symlink()
                else ("not a directory")
            )
            msg = f"{path} is {what}"
            raise ValueError(msg) from exc
