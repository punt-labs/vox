"""Refresh the playing album's parts without blocking playback or the Lux listener.

Manifest reads run on a thread the cache owns (a ReadWorker), serialized behind
a lock with a bounded wait. A timeout releases the lock but cannot stop that
thread, so while a read is stuck, whether begun or still waiting for the thread,
no further read is scheduled: a hung disk costs that one thread, never a slot of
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

from punt_vox.daemon.music_player.deferred_refresh import DeferredRefresh
from punt_vox.daemon.music_player.landing_announcer import LandingAnnouncer, nobody
from punt_vox.daemon.music_player.read_worker import ReadWorker

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part_entry import PartEntry

__all__ = ["PartsCache", "PartsStore"]

logger = logging.getLogger(__name__)


# A disk read of one manifest should never legitimately take this long;
# past this, the caller treats the worker thread as stuck rather than block on
# it indefinitely.
_REFRESH_TIMEOUT_SECONDS: float = 5.0

# A read is called stuck once it has been unfinished for this fraction of the
# deadline. Below the whole deadline on purpose: the caller that times out began
# waiting before the worker was handed the read, so at its timeout the read is a
# hair younger than the deadline. Nothing is lost by calling a merely slow read
# stuck, because the skipped refresh is remembered and runs when the thread frees.
_STUCK_FRACTION: float = 0.5


def _stuck_after() -> float:
    """Return how long a read may be unfinished before it is stuck, at call time."""
    return _REFRESH_TIMEOUT_SECONDS * _STUCK_FRACTION


@final
class PartsStore:
    """Finished parts per album, replaced wholesale by each read.

    A read replaces the mapping in one assignment, so a reader on another thread
    sees it before or after, never half done.
    """

    __slots__ = ("_parts",)
    _parts: dict[AlbumId, tuple[PartEntry, ...]]

    def __new__(cls) -> Self:
        """Create an empty store."""
        self = super().__new__(cls)
        self._parts = {}
        return self

    def get(self, album_id: AlbumId) -> tuple[PartEntry, ...]:
        """Return the album's last-read parts, in order; none if never read."""
        return self._parts.get(album_id, ())

    def read(self, albums: tuple[Album, ...]) -> None:
        """Read each album's manifest from disk and hold its finished parts.

        Blocking, one disk read per album. ``LookupError`` is the catalog's
        documented "this was deleted" contract: such an album is skipped, and when
        no album is left the parts already held stay, because a deleted album sounds
        on to the end of its part. Every other fault propagates rather than freezing
        the parts at their last-known value with nothing to say why.
        """
        fresh: dict[AlbumId, tuple[PartEntry, ...]] = {}
        for album in albums:
            try:
                parts = album.read().parts
            except LookupError:
                logger.debug("album %s is no longer on disk", album.id)
                continue
            fresh[album.id] = tuple(part for part in parts if part.is_ready)
        if fresh:
            self._parts = fresh


@final
class PartsCache:
    """The last-read finished parts of the playing album, refreshed off the hot path.

    ``@final``, with a leading underscore on every method but :meth:`get`,
    :meth:`serialized_refresh`, :meth:`close` and the two state properties, to
    signal internal-use-only -- Python enforces no such thing, and a caller
    holding this instance can still call :meth:`_refresh` directly, which runs
    inline and blocks its event loop. The convention is what keeps it
    internal-only in practice.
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

    def __new__(cls, on_late_landing: Callable[[], None] = nobody) -> Self:
        """Build the cache; *on_late_landing* is how it asks for a repaint.

        Called on the event loop when a refresh the caller had already given
        up waiting for finally lands its parts -- see
        :meth:`LandingAnnouncer.announce`. A cache built without an observer
        has nobody to tell.
        """
        self = super().__new__(cls)
        self._store = PartsStore()
        self._lock = asyncio.Lock()
        self._announcer = LandingAnnouncer(on_late_landing)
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

    @property
    def is_degraded(self) -> bool:
        """Return whether parts are stale because a read is stuck."""
        return self.stuck_since is not None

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

    async def serialized_refresh(self, albums: tuple[Album, ...]) -> None:
        """Refresh off the event loop via :meth:`_refresh`, one caller at a time.

        This is the entry point the real, async path always uses. The one production
        caller today, the single-flighted background repaint, only ever has one logical
        refresh in flight at a time -- but that guarantee is the caller's, not this
        method's: a timed-out call's orphaned dispatch (see module docstring) keeps
        running and keeps holding the lock well after its own caller gave up, so the
        very next call from that same single-flighted caller still has to wait its turn
        behind it rather than race it. Without serialization, both would read their own
        snapshot and unconditionally overwrite the store -- whichever thread happens to
        finish LAST wins, not whichever started most recently. The lock is acquired
        here, on the event loop, before the thread dispatch -- never inside
        :meth:`_refresh` itself, which runs in a worker thread once dispatched and
        cannot await an ``asyncio.Lock`` there -- so a caller that arrives while the
        orphan is still running simply waits its turn instead of racing it.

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

        Only OUR deadline is swallowed. A real disk-level timeout (``OSError``
        with ``errno.ETIMEDOUT``, e.g. a hung NFS mount) is also a
        ``TimeoutError`` in Python (a built-in ``OSError`` subclass), and would
        be caught by an unqualified ``except TimeoutError`` just the same --
        silently misreporting a genuine fault as "gave up waiting" and hiding
        it from :meth:`~punt_vox.daemon.music_player.player.MusicPlayer.
        _try_refresh_parts`. :meth:`asyncio.wait_for` only cancels its inner
        task when ITS OWN deadline elapses, so checking ``task.cancelled()``
        distinguishes the two: cancelled means the deadline fired and this is
        our timeout; not cancelled means the task ran to completion and raised
        that ``TimeoutError`` itself, which is re-raised unchanged.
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
        :meth:`serialized_refresh` in flight. A fault in the read propagates. What was
        read is held, and announces itself: whether a caller is still waiting is the
        caller's state, not this cache's.
        """
        self._store.read(albums)
        self._announcer.announce()
