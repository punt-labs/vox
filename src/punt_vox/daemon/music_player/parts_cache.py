"""Refresh the playing album's parts without blocking playback or the Lux listener.

The manifest and the audio files are read on a thread the cache owns (a ReadWorker),
serialized behind a lock with a bounded wait. A timeout releases the lock but cannot
stop that thread, so while a read is stuck, whether begun or still waiting for the
thread, no further read is scheduled: a hung disk costs that one thread, never a slot of
the loop's shared executor. The newest refresh requested meanwhile is remembered
and runs as soon as the thread is free, so an album that started during the stall
gets its parts. Reads therefore finish in the order they started and each simply
replaces the parts held. A landing notifies the originating loop so committed parts
become visible without another event.
"""

from __future__ import annotations

import asyncio
import logging
import time
from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.music_player.landing_announcer import LandingAnnouncer, nobody
from punt_vox.daemon.music_player.parts_store import PartsState, PartsStore
from punt_vox.daemon.music_player.read_worker import ReadWorker

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.album_details import AlbumDetails
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part_entry import PartEntry

__all__ = ["DeferredRefresh", "PartsCache"]

logger = logging.getLogger(__name__)


# A read of one album should never legitimately take this long;
# past this, the caller treats the worker thread as stuck rather than block on
# it indefinitely.
_REFRESH_TIMEOUT_SECONDS: float = 5.0

# A read is called stuck once it has been unfinished for this fraction of the
# deadline. Below the whole deadline on purpose: the caller that times out began
# waiting before the worker was handed the read, so at its timeout the read is a
# hair younger than the deadline. Nothing is lost by calling a merely slow read
# stuck, because the skipped refresh is remembered and runs when the thread frees.
_STUCK_FRACTION: float = 0.5

# While reads stay stuck, deferrals are logged at WARNING this often at most:
# the first, then one per interval, the rest at DEBUG.
_WARNING_INTERVAL_SECONDS: float = 60.0


def _stuck_after() -> float:
    """Return how long a read may be unfinished before it is stuck, at call time."""
    return _REFRESH_TIMEOUT_SECONDS * _STUCK_FRACTION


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


@final
class PartsCache:
    """The last-read finished parts of the playing album, refreshed off the hot path.

    :meth:`_refresh` is internal: called directly it runs inline and blocks its
    caller's event loop.
    """

    __slots__ = (
        "_announcer",
        "_deferred",
        "_lock",
        "_requests",
        "_store",
        "_worker",
    )
    # The parts themselves. Held rather than inherited so this class keeps one
    # job -- deciding when to read disk.
    _store: PartsStore
    # Guards :meth:`serialized_refresh` so overlapping callers run one at a
    # time instead of racing to overwrite the store with whichever thread
    # happens to finish last. Released early by a timeout -- see module
    # docstring.
    _lock: asyncio.Lock
    # Asks for a repaint when a write lands, from whichever thread wrote it; the
    # observer does nothing when nobody is watching.
    _announcer: LandingAnnouncer
    # Runs every manifest read on a thread this cache owns, so one that never
    # returns strands that thread and nothing else.
    _worker: ReadWorker
    # The newest refresh skipped while a read was stuck, run when it frees up.
    _deferred: DeferredRefresh
    # How many refreshes have been requested. A resumed snapshot compares it at
    # run time: a request made since the snapshot was taken is newer than it.
    _requests: int

    def __new__(cls, on_landing: Callable[[], None] = nobody) -> Self:
        """Build the cache; *on_landing* is how it asks for a repaint.

        Called on the event loop when a refresh the caller had already given
        up waiting for finally lands its parts -- see
        :meth:`LandingAnnouncer.announce`. A cache built without an observer
        has nobody to tell.
        """
        self = super().__new__(cls)
        self._store = PartsStore()
        self._lock = asyncio.Lock()
        self._announcer = LandingAnnouncer(on_landing)
        self._worker = ReadWorker("music-parts-cache", self._resume_pending)
        self._deferred = DeferredRefresh()
        self._requests = 0
        return self

    @property
    def stuck_since(self) -> float | None:
        """Return the monotonic time the stuck read was asked for, ``None`` if none is.

        ``None`` is the healthy state, not a missing value: no read has been
        unfinished longer than the stuck threshold.
        """
        return self._worker.stuck_since(_stuck_after())

    def close(self) -> None:
        """Stop the worker at daemon shutdown and silence everything it feeds.

        A read already running cannot be interrupted, but nothing it finishes
        reaches the loop afterwards: no idle resume, no repaint request. Later
        refreshes return quietly.
        """
        self._worker.shutdown()
        self._announcer.close()
        self._deferred.discard()

    def get(self, album_id: AlbumId) -> tuple[PartEntry, ...]:
        """Return the last-read finished parts of ``album_id``; none if never read."""
        return self._store.get(album_id)

    def details(self, album_id: AlbumId) -> AlbumDetails:
        """Return the names, tempos, lengths and covers of :meth:`get`'s parts."""
        return self._store.details(album_id)

    def state(self, album_id: AlbumId) -> PartsState:
        """Return what became of the last read of ``album_id``'s parts."""
        return self._store.state(album_id)

    async def serialized_refresh(self, albums: tuple[Album, ...]) -> None:
        """Refresh off the event loop via :meth:`_refresh`, one caller at a time.

        The lock is acquired here, on the event loop, before the thread dispatch, so
        a caller waits its turn behind a read whose own caller gave up. Two reads at
        once would each replace the store, and the one that finished last would win,
        not the one that started last.

        Bounded by :data:`_REFRESH_TIMEOUT_SECONDS`: a stuck disk read gives up
        the wait rather than blocking this caller (and everyone serialized
        behind it) forever. The caller is answered with whatever the cache
        already held, while the abandoned worker thread goes on reading. Its
        write, if it ever lands, announces itself through
        :meth:`LandingAnnouncer.announce` so those parts reach the display rather
        than sitting in memory correct and invisible.

        While a read is stuck (:attr:`stuck_since`) no new one is scheduled:
        this call returns at once and remembers its albums, replacing any
        remembered earlier, and :meth:`_resume_pending` runs them the moment
        the thread is free.

        Only OUR deadline is swallowed. A disk-level timeout (``OSError`` with
        ``errno.ETIMEDOUT``, e.g. a hung NFS mount) is also a ``TimeoutError`` in
        Python and must reach the caller, which reports it and tries again.
        :meth:`asyncio.wait_for` cancels its inner task only when its own deadline
        elapses, so ``task.cancelled()`` tells the two apart.
        """
        self._requests += 1
        if (began := self.stuck_since) is not None:
            self._deferred.defer(albums, time.monotonic() - began)
            return
        self._deferred.discard()  # this refresh is newer than anything deferred
        self._announcer.bind_running_loop()
        task = asyncio.ensure_future(self._locked_refresh(albums))
        await self._wait_bounded(task, len(albums))

    @staticmethod
    async def _wait_bounded(task: asyncio.Future[None], album_count: int) -> None:
        """Wait for *task* up to the deadline, then abandon it and its thread."""
        try:
            await asyncio.wait_for(task, timeout=_REFRESH_TIMEOUT_SECONDS)
        except TimeoutError:
            if not task.cancelled():
                raise  # a genuine fault from the read itself, not our deadline
            logger.warning(
                "music: reading the parts of %d albums exceeded %.1fs; "
                "abandoning the wait (they repaint if and when they land)",
                album_count,
                _REFRESH_TIMEOUT_SECONDS,
            )

    async def _locked_refresh(self, albums: tuple[Album, ...]) -> None:
        """Hold :attr:`_lock` across the dispatch, so overlapping callers queue.

        The read that held the lock may have been abandoned by its caller's
        timeout, which frees the lock but not the thread.  So the stuck check
        is repeated here, once the lock is ours: submitting now would queue this
        refresh behind that read to run after its own caller gave up.
        """
        async with self._lock:
            if (began := self.stuck_since) is not None:
                self._deferred.defer(albums, time.monotonic() - began)
                return
            await self._worker.run(partial(self._refresh, albums))

    def _resume_pending(self) -> None:
        """Run the refresh skipped while the thread was stuck, now that it is free.

        Called on the event loop each time a read returns; a no-op unless a
        refresh is waiting.
        """
        albums = self._deferred.take()
        if albums is None:
            return
        task = asyncio.ensure_future(self._resume(albums, self._requests))
        task.add_done_callback(self._log_resumed)

    async def _resume(self, albums: tuple[Album, ...], requested: int) -> None:
        """Refresh *albums*, unless a newer request arrived since they were taken.

        Taking the snapshot and running this task are separate loop turns; a
        request in between is newer than the snapshot, and replaying the
        snapshot after it would overwrite its parts with older ones.
        """
        if requested == self._requests:
            await self.serialized_refresh(albums)

    @staticmethod
    def _log_resumed(task: asyncio.Future[None]) -> None:
        """Surface a fault in the resumed refresh, which no caller awaits."""
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error(
                "music: the deferred read of the album's parts failed", exc_info=exc
            )

    def _refresh(self, albums: tuple[Album, ...]) -> None:
        """Re-read the albums' parts from disk; the one blocking call here.

        Intended to run only via :meth:`serialized_refresh` -- a direct call runs
        inline, blocking whatever event loop called it, and races any concurrent
        :meth:`serialized_refresh` in flight. A fault in the read propagates. Read or
        not, the outcome is held and announces itself: whether a caller is still
        waiting is the caller's state, not this cache's.
        """
        try:
            self._store.read(albums)
        finally:
            self._announcer.announce()
