"""Covers copied out of audio files into a small directory Lux can read them from."""

from __future__ import annotations

import hashlib
import logging
import os
from typing import TYPE_CHECKING, ClassVar, Final, Self, final

from punt_vox.core.atomic_file import AtomicFile
from punt_vox.daemon.path_status import PathStatus

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable
    from pathlib import Path

__all__ = ["CoverShelf"]

logger = logging.getLogger(__name__)

# The first bytes of the two formats Lux is given, whatever the tag claims.
_SUFFIXES: Final = ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG\r\n\x1a\n", ".png"))


@final
class CoverShelf:
    """A directory of pictures named by their content, kept to a bounded size."""

    __slots__ = ("_directory",)
    _directory: Path

    MAX_PICTURE: ClassVar[int] = 8 * 1024 * 1024
    """The largest picture accepted, in bytes."""

    MAX_TOTAL: ClassVar[int] = 64 * 1024 * 1024
    """What the directory may hold, in bytes, beyond the covers in use."""

    def __new__(cls, directory: Path) -> Self:
        """Keep the pictures in ``directory``, made when the first one arrives."""
        self = super().__new__(cls)
        self._directory = directory
        return self

    def put(self, pictures: Iterable[bytes]) -> Path | None:
        """Return the file of the first acceptable picture, writing it if it is new.

        ``None`` when there is none: a picture must be a JPEG or a PNG by its first
        bytes, and no larger than :data:`MAX_PICTURE`.

        Raises:
            OSError: If the picture cannot be written.
        """
        for data in pictures:
            if (suffix := self._suffix(data)) is not None:
                return self._kept(data, suffix)
        return None

    # None: not a picture Lux is given.
    @classmethod
    def _suffix(cls, data: bytes) -> str | None:
        """Return the file suffix of an acceptable picture."""
        if len(data) > cls.MAX_PICTURE:
            logger.warning("music: a cover of %d bytes is too large to show", len(data))
            return None
        return next((end for start, end in _SUFFIXES if data.startswith(start)), None)

    def _kept(self, data: bytes, suffix: str) -> Path:
        """Return the file holding ``data``, written only when it is not there."""
        path = self._directory / f"{hashlib.sha256(data).hexdigest()[:32]}{suffix}"
        if not PathStatus.of(path, follow_symlinks=False).is_regular_file:
            self._directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            AtomicFile(path).replace_bytes(data, mode=0o600)
        return path

    def keep_only_recent(self, in_use: Collection[Path]) -> None:
        """Mark ``in_use`` as just shown, then delete the longest unshown files.

        Files are deleted until the rest fit in :data:`MAX_TOTAL`; one in use never
        is. A fault is logged, not raised: the covers themselves are good.
        """
        try:
            for path in in_use:
                os.utime(path)
            self._evict(in_use)
        except OSError as exc:
            logger.warning("music: could not tidy the covers kept: %s", exc)

    def _evict(self, in_use: Collection[Path]) -> None:
        """Delete the oldest files not in use that go over the total."""
        if not PathStatus.of(self._directory).is_directory:
            return
        spare = [p for p in self._directory.iterdir() if p not in in_use]
        newest_first = sorted(
            ((p.lstat(), p) for p in spare), key=lambda f: f[0].st_mtime, reverse=True
        )
        total = 0
        for status, path in newest_first:
            total += status.st_size
            if total > self.MAX_TOTAL:
                path.unlink(missing_ok=True)
