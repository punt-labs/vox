"""Commit a private cursor and any newly linked directories to disk."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Self, final


@final
class CursorCommit:
    """Own the ordering of directory creation, data sync, and rename for a path."""

    __slots__ = ("_path",)
    _path: Path

    def __new__(cls, path: Path) -> Self:
        """Create the committer for ``path``: a directory or a file it writes."""
        self = super().__new__(cls)
        self._path = path
        return self

    def prepare(self) -> None:
        """Create the path as a directory and sync its entry in its parent."""
        try:
            self._path.mkdir(mode=0o700)
        except FileNotFoundError:
            CursorCommit(self._path.parent).prepare()
            self.prepare()
            return
        except FileExistsError:
            if not self._path.is_dir():
                raise
        self._sync_directory(self._path.parent)

    def write(self, text: str) -> None:
        """Sync private file data before rename and the directory afterward."""
        directory = self._path.parent
        CursorCommit(directory).prepare()
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=directory,
            prefix=f".{self._path.name}.",
            suffix=".tmp",
            delete_on_close=False,
        ) as tmp:
            tmp.write(text)
            tmp.flush()
            os.fchmod(tmp.fileno(), 0o600)
            os.fsync(tmp.fileno())
            tmp.close()
            Path(tmp.name).replace(self._path)
        self._sync_directory(directory)

    @staticmethod
    def _sync_directory(directory: Path) -> None:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
