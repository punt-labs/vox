"""Tests for TrackCountCache: the one place left that reads a track count from disk.

:meth:`_refresh` is the blocking call this cache exists to isolate -- callers are
required to run it via :meth:`serialized_refresh`, which owns the worker thread
(proved in ``test_player.py``, where the caller lives); this module tests its own
behavior in isolation: an
unrefreshed album reads as zero, a refresh picks up the live count, a deleted
album drops out of the refreshed set, and a genuine fault propagates rather than
freezing that album's count silently.

Also covered here: the two safety properties added around the disk read --
:meth:`serialized_refresh` gives up on a stuck refresh after a bounded timeout
rather than blocking its caller forever, and a write from an abandoned refresh
that finally lands after that timeout cannot clobber a newer refresh's result.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.daemon.music_player import (
    deferred_refresh as deferred_refresh_module,
    track_count_cache as track_count_cache_module,
)
from punt_vox.daemon.music_player.read_worker import ReadWorker
from punt_vox.daemon.music_player.track_count_cache import TrackCountCache
from punt_vox.daemon.programs.album_id import AlbumId

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]


async def _await_stuck(cache: TrackCountCache) -> None:
    """Wait until ``cache`` calls its in-flight read stuck.

    A caller's deadline starts before the worker is handed the read, so on a
    loaded host the caller can give up on a read that is still too young to
    count as stuck. Anything asserted about the stuck state waits for it
    rather than assuming the deadline implies it.
    """
    async with asyncio.timeout(5):
        while cache.stuck_since is None:
            await asyncio.sleep(0.005)


class TestGet:
    def test_an_unrefreshed_album_reads_as_zero(self) -> None:
        assert TrackCountCache().get(AlbumId("aa11bb")) == 0


class TestRefresh:
    def test_each_album_gets_its_live_ready_part_count(
        self, album_of: AlbumFactory
    ) -> None:
        one = album_of("aa11bb", name="One", tracks=0, on_disk=5)
        two = album_of("cc22dd", name="Two", tracks=0, on_disk=12)
        cache = TrackCountCache()

        cache._refresh((one, two))
        assert cache.get(one.id) == 5
        assert cache.get(two.id) == 12

    def test_a_later_refresh_replaces_the_earlier_counts(
        self, album_of: AlbumFactory
    ) -> None:
        album = album_of("aa11bb", tracks=0, on_disk=3)
        cache = TrackCountCache()
        cache._refresh((album,))
        assert cache.get(album.id) == 3

        grown = album_of("aa11bb", tracks=0, on_disk=7)
        cache._refresh((grown,))
        assert cache.get(album.id) == 7

    def test_a_deleted_album_drops_out_of_the_refreshed_set(
        self, album_of: AlbumFactory
    ) -> None:
        kept = album_of("aa11bb", name="Kept", tracks=0, on_disk=4)
        gone = album_of("cc22dd", name="Gone", fails_with=LookupError("deleted"))
        cache = TrackCountCache()

        cache._refresh((kept, gone))
        assert cache.get(kept.id) == 4
        assert cache.get(gone.id) == 0  # never cached, not a real zero

    def test_a_deleted_album_does_not_evict_a_stale_but_still_valid_entry(
        self, album_of: AlbumFactory
    ) -> None:
        # A prior refresh cached Gone's count; a later refresh that fails for
        # Gone alone must not wipe Kept's entry -- the whole dict is rebuilt
        # fresh each refresh, per-album, not merged.
        kept = album_of("aa11bb", name="Kept", tracks=0, on_disk=4)
        first_pass = album_of("cc22dd", name="Gone", tracks=0, on_disk=2)
        cache = TrackCountCache()
        cache._refresh((kept, first_pass))
        assert cache.get(kept.id) == 4
        assert cache.get(first_pass.id) == 2

        gone = album_of("cc22dd", name="Gone", fails_with=LookupError("deleted"))
        cache._refresh((kept, gone))
        assert cache.get(kept.id) == 4
        assert cache.get(gone.id) == 0

    def test_a_real_fault_propagates_rather_than_freezing_the_count(
        self, album_of: AlbumFactory
    ) -> None:
        album = album_of("aa11bb", name="Blip", fails_with=OSError("EMFILE"))
        cache = TrackCountCache()
        with pytest.raises(OSError, match="EMFILE"):
            cache._refresh((album,))


class TestSerializedRefresh:
    """The entry point every real caller uses: off the event loop, one at a time.

    :meth:`~punt_vox.daemon.music_player.player.MusicPlayer.install` (the lux
    listener's event loop) and the single-flighted background repaint (the
    control-channel writer's event loop) can both reach this cache at once --
    an install landing while a Part-completion refresh is mid-flight. Without
    serialization, both would build ``fresh`` from their own snapshot and
    unconditionally overwrite ``_counts`` -- whichever thread happens to
    finish LAST wins, not whichever started most recently.
    """

    async def test_it_still_lands_the_live_count(self, album_of: AlbumFactory) -> None:
        album = album_of("aa11bb", tracks=0, on_disk=6)
        cache = TrackCountCache()

        await cache.serialized_refresh((album,))

        assert cache.get(album.id) == 6

    async def test_it_reads_again_after_the_thread_could_not_start(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One refused thread start must not freeze the counts for good."""

        def _refuse(self: threading.Thread) -> None:
            raise RuntimeError("can't start new thread")

        album = album_of("aa11bb", tracks=0, on_disk=5)
        cache = TrackCountCache()
        with monkeypatch.context() as no_threads:
            no_threads.setattr(threading.Thread, "start", _refuse)
            with pytest.raises(RuntimeError, match="can't start new thread"):
                await cache.serialized_refresh((album,))

        await cache.serialized_refresh((album,))

        assert cache.get(album.id) == 5

    async def test_two_concurrent_callers_never_overlap(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A slowed-down refresh body makes an unguarded overlap observable:
        # without the lock, asyncio.gather would dispatch both calls to
        # separate worker threads at once and max_in_flight would reach 2.
        guard = threading.Lock()
        in_flight = 0
        max_in_flight = 0
        real_refresh = TrackCountCache._refresh

        def _slow_refresh(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            nonlocal in_flight, max_in_flight
            with guard:
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
            time.sleep(0.05)
            try:
                real_refresh(self, albums)
            finally:
                with guard:
                    in_flight -= 1

        monkeypatch.setattr(TrackCountCache, "_refresh", _slow_refresh)
        album = album_of("aa11bb", tracks=0, on_disk=5)
        cache = TrackCountCache()

        await asyncio.gather(
            cache.serialized_refresh((album,)), cache.serialized_refresh((album,))
        )

        assert max_in_flight == 1


class TestSerializedRefreshTimeout:
    """A stuck disk read must not block :meth:`serialized_refresh` forever.

    ``install()`` runs inline in the lux listener's event loop, so an
    unbounded wait there freezes the whole connection's event delivery. These
    tests monkeypatch the module's timeout constant down to something the
    test suite can wait out quickly, and let the "stuck" worker thread finish
    on its own after a short, bounded sleep -- it is never left blocked
    forever, only long enough to prove it is orphaned rather than awaited.
    """

    @pytest.fixture(autouse=True)
    async def _end_leftover_tasks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> AsyncIterator[None]:
        """Close every cache a test built, then end the tasks it left pending.

        A read that frees up after its test body ended schedules a resumed
        refresh from the worker's idle callback; left running, the loop
        destroys it mid-flight. Closing a cache silences that callback, so
        nothing new is scheduled while the leftovers are cancelled.
        """
        built: list[TrackCountCache] = []
        build = cast("Callable[..., TrackCountCache]", TrackCountCache.__new__)

        def _recording_new(
            cls: type[TrackCountCache], *args: object, **kwargs: object
        ) -> TrackCountCache:
            built.append(cache := build(cls, *args, **kwargs))
            return cache

        monkeypatch.setattr(TrackCountCache, "__new__", _recording_new)
        yield
        for cache in built:
            cache.close()
        leftovers = asyncio.all_tasks() - {asyncio.current_task()}
        # Only the cache's own refresh tasks may still be winding down; any
        # other pending task is a leak this fixture must not hide.
        strangers = [t for t in leftovers if "TrackCountCache." not in repr(t)]
        for task in leftovers:
            task.cancel()
        done, stuck = (
            await asyncio.wait(leftovers, timeout=5)
            if leftovers
            else (
                set(),
                set(),
            )
        )
        faults = [
            exc
            for t in done
            if not t.cancelled() and (exc := t.exception()) is not None
        ]
        assert not strangers, f"tasks left pending: {strangers}"
        assert not stuck, f"tasks that ignored cancellation: {stuck}"
        assert not faults, f"tasks that failed at teardown: {faults}"

    async def test_close_leaves_no_task_pending_once_the_stuck_read_returns(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        release = threading.Event()

        def _blocks(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            release.wait(timeout=2.0)

        monkeypatch.setattr(TrackCountCache, "_refresh", _blocks)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()
        await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)
        await _await_stuck(cache)
        await cache.serialized_refresh((album,))  # deferred

        cache.close()
        release.set()
        await asyncio.sleep(0.1)

        assert asyncio.all_tasks() == {asyncio.current_task()}

    async def test_a_stuck_refresh_times_out_and_the_caller_is_not_blocked(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)

        def _stuck_refresh(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            time.sleep(0.3)  # much longer than the monkeypatched timeout

        monkeypatch.setattr(TrackCountCache, "_refresh", _stuck_refresh)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()

        # If the timeout did not bound the wait, this would hang the test.
        await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)

        await asyncio.sleep(0.3)  # let the orphaned worker thread finish quietly

    async def test_a_stuck_refresh_logs_a_warning_naming_the_timeout(
        self,
        album_of: AlbumFactory,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        timeout = 0.05
        monkeypatch.setattr(
            track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", timeout
        )

        def _stuck_refresh(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            time.sleep(0.3)

        monkeypatch.setattr(TrackCountCache, "_refresh", _stuck_refresh)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()

        with caplog.at_level(logging.WARNING):
            await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)

        expected = f"exceeded {timeout:.1f}s"
        assert any(expected in r.getMessage() for r in caplog.records)
        await asyncio.sleep(0.3)  # let the orphaned worker thread finish quietly

    async def test_a_write_that_lands_after_the_wait_was_abandoned_repaints(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The counts a caller stopped waiting for must still reach the screen.

        The caller repaints from the stale cache the moment it gives up, so
        if the slow read's counts land in silence they are correct and
        invisible: on an idle catalog nothing else ever schedules another
        refresh, and the Tracks column stays at 0 for good. This is the
        held-vs-displayed miss the whole change exists to close, reached
        through the one door that outlives its caller.
        """
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0)
        real_refresh = TrackCountCache._refresh
        wait_for = asyncio.wait_for
        loop = asyncio.get_running_loop()
        worker_started = asyncio.Event()
        release_worker = threading.Event()
        repainted = asyncio.Event()

        async def _expire_after_worker_starts(
            task: asyncio.Future[None], *, timeout: float
        ) -> None:
            # Cancellation before the executor starts could prevent the read entirely.
            await worker_started.wait()
            await wait_for(task, timeout=timeout)

        def _blocked_refresh(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            loop.call_soon_threadsafe(worker_started.set)
            release_worker.wait()
            real_refresh(self, albums)

        monkeypatch.setattr(TrackCountCache, "_refresh", _blocked_refresh)
        album = album_of("aa11bb", name="Slow", tracks=0, on_disk=7)
        repaints: list[int] = []

        def _repaint() -> None:
            repaints.append(cache.get(album.id))
            repainted.set()

        cache = TrackCountCache(_repaint)

        async with asyncio.timeout(5):
            try:
                with monkeypatch.context() as deadline_patch:
                    deadline_patch.setattr(
                        asyncio, "wait_for", _expire_after_worker_starts
                    )
                    await cache.serialized_refresh((album,))
                assert cache.get(album.id) == 0  # gave up; still stale
                assert repaints == []
            finally:
                release_worker.set()
            await repainted.wait()

        assert cache.get(album.id) == 7
        assert repaints == [7], "the late write must ask for a repaint"

    async def test_a_write_nobody_is_watching_lands_without_complaint(
        self, album_of: AlbumFactory
    ) -> None:
        """A cache built with no observer still answers the same call."""
        album = album_of("aa11bb", tracks=0, on_disk=3)
        cache = TrackCountCache()

        await cache.serialized_refresh((album,))

        assert cache.get(album.id) == 3

    async def test_a_refresh_is_skipped_while_a_read_is_stuck(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        began = threading.Event()
        release = threading.Event()
        reads: list[int] = []

        def _blocking_refresh(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            reads.append(len(albums))
            began.set()
            release.wait(timeout=2.0)

        monkeypatch.setattr(TrackCountCache, "_refresh", _blocking_refresh)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()

        try:
            await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)
            await _await_stuck(cache)
            await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)
            assert await asyncio.to_thread(began.wait, 5.0)
            assert reads == [1]  # the second call never reached the disk
        finally:
            release.set()

    async def test_no_read_queues_behind_one_the_thread_has_not_begun(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A caller can give up before the thread, starved of CPU, begins its read.

        That read still holds the thread's next turn, so later refreshes are
        remembered, newest only, not queued to run after their callers gave up.
        """
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        monkeypatch.setattr(track_count_cache_module, "_stuck_after", lambda: 0.0)
        thread_may_run = threading.Event()
        real_serve = ReadWorker._serve

        def _late_serve(self: ReadWorker) -> None:
            thread_may_run.wait(timeout=5.0)
            real_serve(self)

        reads: list[int] = []
        newest_ran = threading.Event()

        def _record(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            reads.append(len(albums))
            if len(albums) == 3:
                newest_ran.set()

        monkeypatch.setattr(ReadWorker, "_serve", _late_serve)
        monkeypatch.setattr(TrackCountCache, "_refresh", _record)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()

        try:
            for count in (1, 2, 3):
                await cache.serialized_refresh((album,) * count)
        finally:
            thread_may_run.set()
        assert await asyncio.to_thread(newest_ran.wait, 5.0)

        assert reads == [1, 3]

    async def test_the_skipped_refresh_runs_when_the_read_returns(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Albums added while a read was stuck are counted once it frees up."""
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        release = threading.Event()
        real_refresh = TrackCountCache._refresh
        first = True

        def _first_read_blocks(
            self: TrackCountCache, albums: tuple[Album, ...]
        ) -> None:
            nonlocal first
            if first:
                first = False
                release.wait(timeout=2.0)
            real_refresh(self, albums)

        monkeypatch.setattr(TrackCountCache, "_refresh", _first_read_blocks)
        old = album_of("aa11bb", tracks=0, on_disk=4)
        added = album_of("cc22dd", tracks=0, on_disk=9)
        landed = asyncio.Event()
        cache = TrackCountCache(landed.set)
        await asyncio.wait_for(cache.serialized_refresh((old,)), timeout=1.0)
        await asyncio.wait_for(cache.serialized_refresh((old, added)), timeout=1.0)

        release.set()
        async with asyncio.timeout(5):
            while cache.get(added.id) != 9:
                await landed.wait()
                landed.clear()

        assert cache.get(added.id) == 9

    async def test_a_queued_refresh_that_finds_the_read_stuck_is_deferred_not_submitted(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A refresh queued on the lock must not line up behind a stuck read.

        The caller of the read that holds the lock times out and releases it,
        while the thread stays busy.  The refresh waiting on the lock is then
        next; submitting it would queue it behind the stuck read to run after
        its own caller gave up.  It is remembered instead.
        """
        in_read = threading.Event()
        release = threading.Event()
        second_read = threading.Event()
        reads: list[str] = []

        def _first_read_blocks(
            self: TrackCountCache, albums: tuple[Album, ...]
        ) -> None:
            reads.append(str(albums[0].id))
            if len(reads) == 1:
                in_read.set()
                release.wait(timeout=5.0)
            else:
                second_read.set()

        monkeypatch.setattr(TrackCountCache, "_refresh", _first_read_blocks)
        first = album_of("aa11bb", name="One", tracks=0, on_disk=1)
        second = album_of("cc22dd", name="Two", tracks=0, on_disk=1)
        cache = TrackCountCache()
        holder = asyncio.ensure_future(cache._locked_refresh((first,)))  # pyright: ignore[reportPrivateUsage]
        await asyncio.to_thread(in_read.wait, 5.0)
        queued = asyncio.ensure_future(cache._locked_refresh((second,)))  # pyright: ignore[reportPrivateUsage]
        for _ in range(5):
            await asyncio.sleep(0)  # let `queued` reach the lock
        monkeypatch.setattr(track_count_cache_module, "_stuck_after", lambda: 0.0)

        try:
            holder.cancel()  # its caller timed out: the lock is released
            await asyncio.gather(holder, return_exceptions=True)
            for _ in range(5):
                await asyncio.sleep(0)
            assert queued.done()
            assert reads == [str(first.id)]
        finally:
            release.set()
        await asyncio.to_thread(second_read.wait, 5.0)
        assert reads == [str(first.id), str(second.id)]

    async def test_only_the_newest_skipped_refresh_is_remembered(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        release = threading.Event()
        reads: list[tuple[str, ...]] = []

        def _first_read_blocks(
            self: TrackCountCache, albums: tuple[Album, ...]
        ) -> None:
            reads.append(tuple(str(a.id) for a in albums))
            if len(reads) == 1:
                release.wait(timeout=2.0)

        monkeypatch.setattr(TrackCountCache, "_refresh", _first_read_blocks)
        one = album_of("aa11bb", name="One", tracks=0, on_disk=1)
        two = album_of("cc22dd", name="Two", tracks=0, on_disk=1)
        cache = TrackCountCache()
        await asyncio.wait_for(cache.serialized_refresh((one,)), timeout=1.0)
        await _await_stuck(cache)
        await cache.serialized_refresh((one,))
        await cache.serialized_refresh((one, two))

        release.set()
        async with asyncio.timeout(5):
            while len(reads) < 2:
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)

        assert reads == [("aa11bb",), ("aa11bb", "cc22dd")]

    async def test_a_stuck_read_marks_the_cache_degraded_with_its_start_time(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        release = threading.Event()

        def _blocks(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            release.wait(timeout=2.0)

        monkeypatch.setattr(TrackCountCache, "_refresh", _blocks)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()
        healthy_at_first = (cache.is_degraded, cache.stuck_since)
        assert healthy_at_first == (False, None)
        before = time.monotonic()

        try:
            await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)
            await _await_stuck(cache)
            during = (cache.is_degraded, cache.stuck_since)
        finally:
            release.set()
        async with asyncio.timeout(5):
            while cache.is_degraded:
                await asyncio.sleep(0.01)
        after = (cache.is_degraded, cache.stuck_since)

        assert during[0] is True
        assert during[1] is not None
        assert before <= during[1] <= time.monotonic()
        assert after == (False, None)

    async def test_the_skip_warning_is_rate_limited(
        self,
        album_of: AlbumFactory,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        release = threading.Event()

        def _blocks(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            release.wait(timeout=2.0)

        monkeypatch.setattr(TrackCountCache, "_refresh", _blocks)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()
        await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)
        await _await_stuck(cache)
        logger_name = deferred_refresh_module.__name__

        try:
            with caplog.at_level(logging.DEBUG, logger=logger_name):
                for _ in range(5):
                    await cache.serialized_refresh((album,))
        finally:
            release.set()

        deferred = [r for r in caplog.records if "deferring" in r.getMessage()]
        assert [r.levelno for r in deferred] == [logging.WARNING]  # first only

    async def test_the_skip_warning_repeats_after_the_interval(
        self,
        album_of: AlbumFactory,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        monkeypatch.setattr(deferred_refresh_module, "_WARNING_INTERVAL_SECONDS", 0.0)
        release = threading.Event()

        def _blocks(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            release.wait(timeout=2.0)

        monkeypatch.setattr(TrackCountCache, "_refresh", _blocks)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()
        await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)
        await _await_stuck(cache)
        logger_name = deferred_refresh_module.__name__

        try:
            with caplog.at_level(logging.WARNING, logger=logger_name):
                await cache.serialized_refresh((album,))
                await cache.serialized_refresh((album,))
        finally:
            release.set()

        deferred = [r for r in caplog.records if "deferring" in r.getMessage()]
        assert len(deferred) == 2

    async def test_stuck_reads_never_exhaust_the_shared_executor(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.01)
        release = threading.Event()

        def _never_returns(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            release.wait(timeout=30.0)

        monkeypatch.setattr(TrackCountCache, "_refresh", _never_returns)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()
        # More timeouts than the shared executor has threads.
        timeouts = (os.cpu_count() or 1) + 8

        try:
            for _ in range(timeouts):
                await cache.serialized_refresh((album,))
            result = await asyncio.wait_for(asyncio.to_thread(int, "7"), timeout=2.0)
        finally:
            release.set()

        assert result == 7

    async def test_a_refresh_after_close_returns_quietly_and_reads_nothing(
        self, album_of: AlbumFactory
    ) -> None:
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()
        cache.close()

        await cache.serialized_refresh((album,))

        assert cache.get(album.id) == 0

    async def test_close_silences_the_landing_observer(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        release = threading.Event()
        started = threading.Event()
        landed: list[bool] = []

        def _late_read(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            started.set()
            release.wait(timeout=2.0)
            self._announcer.announce()

        monkeypatch.setattr(TrackCountCache, "_refresh", _late_read)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache(lambda: landed.append(True))
        await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)
        await asyncio.to_thread(started.wait, 2.0)

        cache.close()
        release.set()
        await asyncio.sleep(0.1)

        assert landed == []

    async def test_close_discards_the_deferred_refresh_so_nothing_resumes(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(track_count_cache_module, "_REFRESH_TIMEOUT_SECONDS", 0.05)
        release = threading.Event()
        reads: list[int] = []

        def _blocks(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            reads.append(len(albums))
            release.wait(timeout=2.0)

        monkeypatch.setattr(TrackCountCache, "_refresh", _blocks)
        album = album_of("aa11bb", tracks=0, on_disk=1)
        cache = TrackCountCache()
        await asyncio.wait_for(cache.serialized_refresh((album,)), timeout=1.0)
        await _await_stuck(cache)
        await cache.serialized_refresh((album,))  # deferred

        cache.close()
        release.set()
        await asyncio.sleep(0.1)

        assert reads == [1]

    async def test_an_older_deferred_snapshot_is_not_replayed_over_a_newer_refresh(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A refresh made after the thread freed supersedes the deferred one.

        The idle callback reaches the loop a moment after the thread frees, so
        a new refresh can run first; replaying the older snapshot after it
        would leave the new album at zero.
        """
        reads: list[tuple[str, ...]] = []
        real_refresh = TrackCountCache._refresh

        def _recording(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            reads.append(tuple(str(a.id) for a in albums))
            real_refresh(self, albums)

        monkeypatch.setattr(TrackCountCache, "_refresh", _recording)
        old = album_of("aa11bb", tracks=0, on_disk=1)
        new = album_of("cc22dd", tracks=0, on_disk=2)
        cache = TrackCountCache()
        cache._deferred.defer((old,), 1.0)  # pyright: ignore[reportPrivateUsage]

        await cache.serialized_refresh((old, new))
        cache._resume_pending()  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(0.1)

        assert reads == [("aa11bb", "cc22dd")]

    async def test_a_snapshot_resumed_before_a_newer_request_runs_is_dropped(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A request made after the snapshot was taken, before its task ran, wins.

        The resumed snapshot is scheduled as a task; a newer request that
        arrives before that task runs must not be followed by the older read.
        """
        reads: list[tuple[str, ...]] = []
        real_refresh = TrackCountCache._refresh

        def _recording(self: TrackCountCache, albums: tuple[Album, ...]) -> None:
            reads.append(tuple(str(a.id) for a in albums))
            real_refresh(self, albums)

        monkeypatch.setattr(TrackCountCache, "_refresh", _recording)
        old = album_of("aa11bb", tracks=0, on_disk=1)
        new = album_of("cc22dd", tracks=0, on_disk=2)
        cache = TrackCountCache()
        cache._deferred.defer((old,), 1.0)  # pyright: ignore[reportPrivateUsage]

        cache._resume_pending()  # pyright: ignore[reportPrivateUsage]
        await cache.serialized_refresh((old, new))
        await asyncio.sleep(0.1)

        assert reads == [("aa11bb", "cc22dd")]

    async def test_a_genuine_disk_timeout_propagates_rather_than_being_swallowed(
        self, album_of: AlbumFactory
    ) -> None:
        # A real disk-level timeout (e.g. errno.ETIMEDOUT from a hung NFS
        # mount) raises TimeoutError too -- a built-in OSError subclass --
        # and this one completes well within the default
        # _REFRESH_TIMEOUT_SECONDS. It must not be mistaken for wait_for's
        # own deadline and swallowed as "gave up waiting".
        album = album_of("aa11bb", fails_with=TimeoutError("ETIMEDOUT"))
        with pytest.raises(TimeoutError, match="ETIMEDOUT"):
            await TrackCountCache().serialized_refresh((album,))
