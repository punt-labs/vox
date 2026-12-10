"""Serialize a read-modify-write with an exclusive lock on a sibling lock file."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import stat
import time
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

__all__ = ["SiblingLock"]


@final
class SiblingLock:
    """An exclusive ``flock`` on a sibling of a host file, held across a whole RMW.

    ``tool-enable-disable.md`` § 2.4 mandates locking a **sibling**, never the
    host itself: the atomic rename that replaces the host swaps its inode, so a
    lock held on the host travels with the dead inode and the next writer
    serializes against nothing. The lock name is **tool-agnostic**
    (``.<host>.punt-import.lock``) so every punt CLI mutating the same host file
    takes the identical lock -- a per-tool name would serialize a tool only
    against itself and leave the cross-tool lost update in place.

    Acquisition is **bounded**: a blocking ``LOCK_EX`` would hang the CLI/MCP
    forever if a peer wedged the lock, so instead poll non-blocking a fixed
    number of times and raise :class:`TimeoutError` once the window elapses.
    """

    __slots__ = ("_host", "_mode", "_path")

    _host: Path
    _mode: int
    _path: Path

    # ~5s total: an honest RMW holds the lock for milliseconds, so anything past
    # this window is a wedged peer, not normal contention.
    _ACQUIRE_ATTEMPTS = 50
    _ACQUIRE_INTERVAL_S = 0.1

    def __new__(
        cls,
        host_path: Path,
        *,
        lock_path: Path | None = None,
        mode: int = 0o600,
    ) -> Self:
        """Create a sibling lock."""
        self = super().__new__(cls)
        self._host = host_path
        self._mode = mode
        self._path = (
            lock_path or host_path.parent / f".{host_path.name}.punt-import.lock"
        )
        return self

    @property
    def path(self) -> Path:
        """Return the lock file path (a host sibling unless explicitly supplied)."""
        return self._path

    # Never followed, never truncated, private by default: a root process taking the
    # lock in a user's directory must not write through a planted symlink.
    # O_NONBLOCK so a FIFO planted at the name cannot hang the open; the type
    # check in :meth:`_open` then refuses it.
    _OPEN_FLAGS = (
        os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    )

    @contextlib.contextmanager
    def held(self, *, dir_fd: int | None = None) -> Generator[None]:
        """Hold the exclusive lock for the duration of the ``with`` block.

        With *dir_fd* (a descriptor for the lock's directory), the lock opens
        relative to it, so a rename of that directory cannot move the lock.
        A symlink at the lock path raises ``OSError`` (``ELOOP``) and is left
        untouched, as is whatever it points at.

        Writable descriptors support exclusive locks on NFS. Readable shared
        locks fall back to read-only descriptors when write access is denied.

        Raises:
            OSError: If the lock cannot be opened or acquired safely.
        """
        if dir_fd is None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
        lock = self._open(dir_fd)
        try:
            self._acquire(lock)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
        finally:
            os.close(lock)

    def _open(self, dir_fd: int | None) -> int:
        """Open the lock file, refusing anything that is not a regular file.

        Raises:
            ValueError: Something other than a regular file is at the lock path.
            OSError: The lock cannot be opened.
        """
        lock = self._open_refusing_pipes(dir_fd)
        if not stat.S_ISREG(os.fstat(lock).st_mode):
            os.close(lock)
            msg = f"{self._path} is not a regular file; refusing to lock on it"
            raise ValueError(msg)
        return lock

    def _open_refusing_pipes(self, dir_fd: int | None) -> int:
        """Open the lock file; a named pipe with no reader is a refusal.

        Opening a pipe for writing without waiting fails with ``ENXIO``, which
        would otherwise reach the user as a traceback.
        """
        try:
            return self._open_any(dir_fd)
        except OSError as exc:
            if exc.errno != errno.ENXIO:
                raise
            msg = f"{self._path} is not a regular file; refusing to lock on it"
            raise ValueError(msg) from exc

    def _open_any(self, dir_fd: int | None) -> int:
        """Open the lock file, read-only when it cannot be opened for writing."""
        path = self._path if dir_fd is None else self._path.name
        try:
            return os.open(path, self._OPEN_FLAGS, self._mode, dir_fd=dir_fd)
        except PermissionError:
            flags = self._OPEN_FLAGS & ~os.O_WRONLY
            return os.open(path, flags, self._mode, dir_fd=dir_fd)

    def _acquire(self, lock: int) -> None:
        """Take the exclusive lock, retrying on contention, then failing loud.

        Only ``BlockingIOError`` (EAGAIN/EWOULDBLOCK) is contention worth a
        bounded retry; every other ``OSError`` (ENOLCK, an ``flock``-less
        filesystem, EBADF) propagates at once, never a false ``TimeoutError``.
        """
        for _ in range(self._ACQUIRE_ATTEMPTS):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                time.sleep(self._ACQUIRE_INTERVAL_S)
            else:
                return
        msg = f"another vox/punt process is writing {self._host}; retry"
        raise TimeoutError(msg)
