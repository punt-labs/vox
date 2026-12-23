"""Remember which unreadable albums were already logged, so each is logged once."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["UnreadableLog"]

logger = logging.getLogger(__name__)


@final
class UnreadableLog:
    """Log an unreadable album when it first fails or its error changes."""

    __slots__ = ("_seen",)
    # Keyed by album id, not folder: a sync may rename the folder of an
    # unreadable album, and the rename is not a new fault.
    _seen: dict[str, str]  # album id -> the error already logged for it

    def __new__(cls) -> Self:
        """Create a log that has reported nothing."""
        self = super().__new__(cls)
        self._seen = {}
        return self

    def report(self, album: Album, error: str) -> None:
        """Log ``error`` for the album unless this exact error was already logged."""
        album_id = album.id.value
        if self._seen.get(album_id) != error:
            self._seen[album_id] = error
            logger.error(
                "unreadable album %s at %s: %s", album_id, album.locator, error
            )

    def clear(self, album: Album) -> None:
        """Forget the album: it reads again, so a later fault is news."""
        self._seen.pop(album.id.value, None)
