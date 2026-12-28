"""Measure a store file off-loop and retain the opened file for the sender."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import logging
import os
import stat
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from threading import Event
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.audio import FETCH_CHUNK_BYTES

if TYPE_CHECKING:
    from pathlib import Path
    from typing import BinaryIO

__all__ = ["FetchDigest", "MeasuredFile", "open_regular_file"]

logger = logging.getLogger(__name__)

_MAX_CONCURRENT_MEASUREMENTS = 2


def open_regular_file(path: Path) -> BinaryIO:
    """Open *path* for reading only if it is a regular file, without ever waiting.

    A path can be swapped after a caller checked it. A link is not
    followed, and a named pipe does not hold the open until a writer comes: the
    type is checked on the opened descriptor.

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


@dataclass(frozen=True, slots=True)
class MeasuredFile:
    """An open, rewound file with the metadata announced to the client."""

    handle: BinaryIO
    total: int
    chunks: int
    sha256: str

    def begin_frame(self, ref: str) -> dict[str, object]:
        """Return the ``fetch_begin`` frame announcing this file's totals."""
        return {
            "type": "fetch_begin",
            "ref": ref,
            "bytes": self.total,
            "chunks": self.chunks,
            "sha256": self.sha256,
        }

    def end_frame(self, ref: str) -> dict[str, object]:
        """Return the ``fetch_end`` frame closing a complete transfer."""
        return {"type": "fetch_end", "ref": ref, "bytes": self.total}

    def slices(self, chunk_bytes: int) -> Iterator[bytes]:
        """Yield exactly ``total`` bytes in reads of at most *chunk_bytes*.

        Bounded by the declared total, not the live file size: a file grown
        after the measure pass transfers exactly its declared prefix.

        Raises:
            OSError: If the file ends before the declared total.
        """
        sent = 0
        while sent < self.total:
            slice_ = self.handle.read(min(chunk_bytes, self.total - sent))
            if not slice_:
                msg = f"file changed mid-fetch: sent {sent} of {self.total} bytes"
                raise OSError(msg)
            sent += len(slice_)
            yield slice_


@final
class FetchDigest:
    """Bound a daemon's digest work so downloads leave workers for other RPCs."""

    __slots__ = ("_chunk_bytes", "_slots")

    _chunk_bytes: int
    _slots: asyncio.Semaphore

    def __new__(cls, chunk_bytes: int = FETCH_CHUNK_BYTES) -> Self:
        """Set the read size for both passes of associated transfers.

        Raises:
            ValueError: If chunk_bytes is not positive.
        """
        if chunk_bytes <= 0:
            msg = f"chunk_bytes must be positive, got {chunk_bytes}"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._chunk_bytes = chunk_bytes
        self._slots = asyncio.Semaphore(_MAX_CONCURRENT_MEASUREMENTS)
        return self

    @property
    def chunk_bytes(self) -> int:
        """Return the maximum raw bytes per read and per data frame."""
        return self._chunk_bytes

    async def measure(self, path: Path) -> MeasuredFile:
        """Measure in a worker and transfer ownership of the opened file."""
        await self._slots.acquire()
        stopped = Event()
        try:
            work = asyncio.get_running_loop().run_in_executor(
                None, self._read, path, stopped
            )
        except BaseException:
            self._slots.release()
            raise
        work.add_done_callback(self._release_slot)
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            stopped.set()
            work.add_done_callback(self._discard)
            raise

    def _release_slot(self, _: asyncio.Future[MeasuredFile]) -> None:
        self._slots.release()

    def _read(self, path: Path, stopped: Event) -> MeasuredFile:
        if stopped.is_set():
            raise asyncio.CancelledError
        hasher = hashlib.sha256()
        total = 0
        with ExitStack() as cleanup:
            handle = cleanup.enter_context(self._open(path))
            while not stopped.is_set():
                data = handle.read(self._chunk_bytes)
                if not data:
                    handle.seek(0)
                    chunks = -(-total // self._chunk_bytes)
                    measured = MeasuredFile(handle, total, chunks, hasher.hexdigest())
                    cleanup.pop_all()
                    return measured
                hasher.update(data)
                total += len(data)
            raise asyncio.CancelledError

    @staticmethod
    def _open(path: Path) -> BinaryIO:
        # The path was checked before awaiting a worker, so it may have changed.
        return open_regular_file(path)

    @staticmethod
    def _discard(work: asyncio.Future[MeasuredFile]) -> None:
        if work.cancelled():
            return
        try:
            work.result().handle.close()
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Abandoned fetch measurement failed")
