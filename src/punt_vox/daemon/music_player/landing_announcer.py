"""Tell the event loop that counts were committed on a worker thread."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["LandingAnnouncer"]

logger = logging.getLogger(__name__)


def _nobody() -> None:
    """Absorb a repaint request once the announcer is closed."""


@final
class LandingAnnouncer:
    """Post a repaint request back to the loop a refresh was dispatched from.

    The write may have happened on a worker thread whose caller gave up
    waiting for it seconds ago. The caller already repainted from the stale
    counts, so without a signal the live counts would sit in memory, correct
    and invisible, until some unrelated change scheduled another refresh. On
    an idle catalog that is never.

    Every committed write announces, not only a late one: whether a caller is
    still waiting is the caller's state, not this class's. An announcement
    nobody needed costs one render that the scene diff answers with no push.
    """

    __slots__ = ("_loop", "_observer")

    # The loop to post to, captured at dispatch. ``None`` until the first
    # refresh is dispatched: before that there is nothing to post to.
    _loop: asyncio.AbstractEventLoop | None
    _observer: Callable[[], None]

    def __new__(cls, observer: Callable[[], None]) -> Self:
        """Create an announcer that calls *observer* on the dispatching loop."""
        self = super().__new__(cls)
        self._observer = observer
        self._loop = None
        return self

    def close(self) -> None:
        """Stop announcing: later and already-posted writes reach no observer.

        Dropping the loop as well means a later write posts nothing at all.
        """
        self._observer = _nobody
        self._loop = None

    def bind_running_loop(self) -> None:
        """Remember the loop the caller is running on."""
        self._loop = asyncio.get_running_loop()

    def announce(self) -> None:
        """Ask the bound loop to call the observer; safe from any thread.

        A loop already closed (the daemon is shutting down) raises, and there
        is nothing left to repaint by then.
        """
        if self._loop is None:
            return
        try:
            self._loop.call_soon_threadsafe(self._deliver)
        except RuntimeError:
            logger.debug("music: no live loop to repaint on; the daemon is stopping")

    def _deliver(self) -> None:
        """Call the observer as it is now, so a close after posting still wins."""
        self._observer()
