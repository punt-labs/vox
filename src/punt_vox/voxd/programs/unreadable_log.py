"""Remember which unreadable albums were already logged, so each is logged once."""

from __future__ import annotations

import logging
from typing import Self, final

__all__ = ["UnreadableLog"]

logger = logging.getLogger(__name__)


@final
class UnreadableLog:
    """Log an unreadable album when it first fails or its error changes."""

    __slots__ = ("_seen",)
    _seen: dict[str, str]  # album locator -> the error already logged for it

    def __new__(cls) -> Self:
        """Create a log that has reported nothing."""
        self = super().__new__(cls)
        self._seen = {}
        return self

    def report(self, album_id: str, locator: str, error: str) -> None:
        """Log ``error`` for the album unless this exact error was already logged."""
        if self._seen.get(locator) != error:
            self._seen[locator] = error
            logger.error("unreadable album %s at %s: %s", album_id, locator, error)

    def clear(self, locator: str) -> None:
        """Forget the album: it reads again, so a later fault is news."""
        self._seen.pop(locator, None)
