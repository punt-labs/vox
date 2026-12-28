"""Keep the playing album's parts read, in the background and one read at a time.

:class:`PartsRefresher` is what the music player asks for a refresh. The player asks
from a synchronous hot path (the control-channel single-writer) that must never await
disk I/O itself, and it asks often: once per completed Part. So the refresher runs its
reads through a :class:`SingleFlightRefresh`, which holds the one background task and
its strong reference (asyncio only weakly tracks a fire-and-forget task, and a
collected one can vanish mid-flight with a "Task was destroyed" warning).

A :meth:`SingleFlightRefresh.schedule` call that arrives while a run is in flight never
queues a second task -- it sets a pending flag, and the run already executing loops
once more, immediately after it finishes, before clearing the guard. That follow-up is
what makes a dropped call's effect not lost: the extra pass re-reads whatever state
changed during the drop window. A burst of several drops still collapses to exactly
one follow-up, never one per drop, because the pending marker is a flag, not a
counter. That is only safe when ``work()`` re-reads whatever state it needs at
execution time rather than closing over a snapshot captured when it was scheduled.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.music_player.parts_cache import PartsCache
from punt_vox.daemon.music_player.parts_store import PartsState
from punt_vox.daemon.music_player.retry_timer import RetryTimer

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from punt_vox.daemon.programs.album_details import AlbumDetails
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part_entry import PartEntry

__all__ = ["PartsRefresher", "SingleFlightRefresh"]

logger = logging.getLogger(__name__)

# The wait before a read that failed is made again the first time.
_RETRY_SECONDS = 1.0


@final
class SingleFlightRefresh:
    """Fire ``work`` in the background; a call while one runs joins a follow-up."""

    __slots__ = ("_pending", "_running", "_task")
    _running: bool
    # Set by a schedule() call dropped while a run is in flight; consumed by
    # _run's loop, which clears it and runs work() once more before releasing
    # the guard. A flag, not a counter, so any number of drops in one run
    # still produce exactly one follow-up.
    _pending: bool
    _task: asyncio.Task[None] | None

    def __new__(cls) -> Self:
        """Create a single flight refresh."""
        self = super().__new__(cls)
        self._running = False
        self._pending = False
        self._task = None
        return self

    @property
    def running(self) -> bool:
        """Return whether a scheduled run (or its pending follow-up) is in flight."""
        return self._running

    def schedule(self, work: Callable[[], Coroutine[object, object, None]]) -> None:
        """Fire ``work()`` in the background, or mark a follow-up if one is running.

        Never blocks the caller: this only creates the task (or flips the
        pending flag) and returns. A ``schedule()`` call while one is already
        in flight does not queue a second task -- it sets :attr:`_pending`,
        and the run already executing loops once more, immediately after it
        finishes, before releasing the guard. That follow-up re-reads
        whatever state changed during the drop, so a caller relying on it to
        "see" a dropped call's effect must ensure its ``work()`` re-reads live
        state at execution time rather than closing over a snapshot captured
        when ``schedule()`` was called.
        :class:`PartsRefresher` satisfies this because it looks up what plays when
        the work runs.

        The drop is logged at debug: a burst of routine coalescing during a
        normal fast refresh looks the same in the logs as a call dropped while
        the background refresh is stuck (or has been dead a long time) unless
        each drop leaves its own trace to compare timestamps against.
        """
        if self._running:
            self._pending = True
            logger.debug("single-flight: call coalesced, a run is already in flight")
            return
        self._running = True
        self._task = asyncio.create_task(self._run(work))

    async def _run(self, work: Callable[[], Coroutine[object, object, None]]) -> None:
        """Run ``work``, looping once more per pending follow-up, then clear the guard.

        A raising ``work`` is logged and swallowed here, not left to surface as
        an "exception was never retrieved" warning against the untracked task --
        nothing awaits it, by design, since scheduling is fire-and-forget. The
        guard (:attr:`_running`) stays set across every follow-up loop, not
        just the first pass, so a schedule() call arriving during a follow-up
        coalesces into the next one rather than starting a second task.
        """
        try:
            while True:
                try:
                    await work()
                except Exception:
                    logger.exception("single-flight background work failed")
                if not self._pending:
                    break
                self._pending = False
        finally:
            self._running = False
            self._task = None


@final
class PartsRefresher:
    """Read the playing album's parts when asked, and again after a failed read.

    ``playing`` says which album to read, asked at the moment of the read; it returns
    none while nothing or several albums play. ``repaint`` is called on the event loop
    whenever a read has ended, well or badly.
    """

    __slots__ = ("_cache", "_flight", "_playing", "_repaint", "_retry")
    _playing: Callable[[], tuple[Album, ...]]
    _repaint: Callable[[], None]
    _cache: PartsCache
    _flight: SingleFlightRefresh
    _retry: RetryTimer

    def __new__(
        cls, playing: Callable[[], tuple[Album, ...]], repaint: Callable[[], None]
    ) -> Self:
        """Create a refresher that has read nothing yet."""
        self = super().__new__(cls)
        self._playing = playing
        self._repaint = repaint
        self._cache = PartsCache(self._landed)
        self._flight = SingleFlightRefresh()
        self._retry = RetryTimer(self.schedule, _RETRY_SECONDS)
        return self

    def close(self) -> None:
        """Stop reading and retrying: the daemon is shutting down."""
        self._retry.succeeded()
        self._cache.close()

    def get(self, album_id: AlbumId) -> tuple[PartEntry, ...]:
        """Return the album's finished parts as last read; never reads the disk."""
        return self._cache.get(album_id)

    def details(self, album_id: AlbumId) -> AlbumDetails:
        """Return the names, tempos, lengths and covers of :meth:`get`'s parts."""
        return self._cache.details(album_id)

    def state(self, album_id: AlbumId) -> PartsState:
        """Return why :meth:`get` has the parts it has.

        An album the catalog has dropped is never read, so it counts as deleted.
        """
        state = self._cache.state(album_id)
        if state is PartsState.UNREAD and not self._playing():
            return PartsState.DELETED
        return state

    def schedule(self) -> None:
        """Read the playing album's parts in the background; return at once.

        A call while a read is in flight makes that run look again when it ends, so
        an album that started meanwhile gets its parts without another change.
        """
        self._flight.schedule(self.refresh)

    async def refresh(self) -> None:
        """Read the parts of what plays now; log a failure and arrange another read.

        ``OSError`` covers disk pressure, descriptor exhaustion and a genuine
        read-level timeout; ``ValueError`` a corrupt manifest; ``RuntimeError`` a
        reader thread the system would not start. Any other exception is a bug and
        propagates rather than being logged as a bad disk. A failure that lasts is
        logged as an error once.
        """
        playing = self._playing()
        if not playing:
            self._retry.succeeded()
            return
        level = logging.DEBUG if self._retry.is_failing else logging.ERROR
        try:
            await self._cache.serialized_refresh(playing)
        except (OSError, ValueError, RuntimeError):
            logger.log(
                level,
                "music: could not read the parts of the playing album; trying again",
                exc_info=True,
            )
            self._retry.failed()

    def _landed(self) -> None:
        """Repaint once a read has ended; read again if this one failed.

        The read may be one whose caller stopped waiting long ago, so its failure
        reaches nobody else. The parts are correct but invisible until a repaint, and
        on a quiet catalog nothing else asks for one.
        """
        if any(self.state(a.id) is PartsState.UNREADABLE for a in self._playing()):
            self._retry.failed()
        else:
            self._retry.succeeded()
        self._repaint()
