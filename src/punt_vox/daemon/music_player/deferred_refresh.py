"""The refresh asked for while reads were stuck, held until the thread is free."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["DeferredRefresh"]

logger = logging.getLogger(__name__)

# While reads stay stuck, deferrals are logged at WARNING this often at most:
# the first, then one per interval, the rest at DEBUG.
_WARNING_INTERVAL_SECONDS: float = 60.0


@final
class DeferredRefresh:
    """Hold the newest deferred refresh, and say so without flooding the log.

    A refresh asked for while a read is stuck cannot run, but dropping it would
    leave an album started meanwhile without its parts. Only the newest request
    matters: each read replaces what is held, so an older one is superseded.
    """

    __slots__ = ("_last_warning", "_pending")

    # The albums of the newest deferred refresh; ``None`` is the state "nothing
    # is waiting", not a missing value.
    _pending: tuple[Album, ...] | None
    # Monotonic time of the last WARNING; ``None`` before the first.
    _last_warning: float | None

    def __new__(cls) -> Self:
        """Create an empty holder."""
        self = super().__new__(cls)
        self._pending = None
        self._last_warning = None
        return self

    def defer(self, albums: tuple[Album, ...], stuck_for: float) -> None:
        """Remember *albums*, replacing any earlier deferral, and log it."""
        self._pending = albums
        now = time.monotonic()
        last = self._last_warning
        if last is not None and now - last < _WARNING_INTERVAL_SECONDS:
            logger.debug("music: refresh for %d albums deferred", len(albums))
            return
        self._last_warning = now
        logger.warning(
            "music: a read of an album's parts has been stuck for %.1fs; "
            "deferring the refresh for %d albums until it returns",
            stuck_for,
            len(albums),
        )

    def discard(self) -> None:
        """Forget any deferred refresh: a newer one has run, or the cache closed."""
        self._pending = None

    def take(self) -> tuple[Album, ...] | None:
        """Return the deferred albums and forget them; ``None`` if none waits."""
        albums, self._pending = self._pending, None
        if albums is not None:
            self._last_warning = None
        return albums
