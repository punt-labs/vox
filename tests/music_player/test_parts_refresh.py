"""Tests for :mod:`punt_vox.daemon.music_player.parts_refresh`."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import TYPE_CHECKING, final

import pytest

from punt_vox.daemon.music_player import parts_refresh
from punt_vox.daemon.music_player.parts_refresh import (
    PartsRefresher,
    SingleFlightRefresh,
)
from punt_vox.daemon.music_player.parts_store import PartsState

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]


async def test_schedule_runs_the_work_in_the_background() -> None:
    ran = asyncio.Event()

    async def _work() -> None:
        ran.set()

    refresher = SingleFlightRefresh()
    refresher.schedule(_work)
    await asyncio.wait_for(ran.wait(), timeout=1.0)


async def test_running_is_false_before_anything_is_scheduled() -> None:
    assert not SingleFlightRefresh().running


async def test_running_is_true_while_a_run_is_in_flight() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def _work() -> None:
        started.set()
        await release.wait()

    refresher = SingleFlightRefresh()
    refresher.schedule(_work)
    await asyncio.wait_for(started.wait(), timeout=1.0)

    assert refresher.running

    release.set()  # let the task finish so the test doesn't leak it


async def test_running_is_false_again_once_the_run_completes() -> None:
    release = asyncio.Event()

    async def _work() -> None:
        await release.wait()

    refresher = SingleFlightRefresh()
    refresher.schedule(_work)
    await asyncio.sleep(0)
    release.set()
    await asyncio.sleep(0.01)

    assert not refresher.running


async def test_a_call_while_running_coalesces_into_one_follow_up_run() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def _work() -> None:
        nonlocal calls
        calls += 1
        started.set()
        # Only the first call blocks on release -- the follow-up run must be
        # free to complete on its own once release fires.
        if calls == 1:
            await release.wait()

    refresher = SingleFlightRefresh()
    refresher.schedule(_work)
    await asyncio.wait_for(started.wait(), timeout=1.0)
    refresher.schedule(_work)  # coalesced -- marks a pending follow-up
    refresher.schedule(_work)  # coalesced again -- still just one pending flag

    release.set()
    await asyncio.sleep(0.01)

    # A burst of two coalesced calls still yields exactly one follow-up, not
    # one extra run per call: the flag has no count to accumulate.
    assert calls == 2
    assert refresher.running is False


async def test_a_call_while_running_logs_at_debug(
    caplog: pytest.LogCaptureFixture,
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def _work() -> None:
        started.set()
        await release.wait()

    refresher = SingleFlightRefresh()
    refresher.schedule(_work)
    await asyncio.wait_for(started.wait(), timeout=1.0)

    with caplog.at_level(logging.DEBUG):
        refresher.schedule(_work)  # coalesced -- the first run is still in flight

    release.set()
    await asyncio.sleep(0.01)

    assert any(
        "coalesced" in r.getMessage() and "in flight" in r.getMessage()
        for r in caplog.records
    )


async def test_a_later_call_after_completion_runs_again() -> None:
    calls = 0

    async def _work() -> None:
        nonlocal calls
        calls += 1

    refresher = SingleFlightRefresh()
    refresher.schedule(_work)
    await asyncio.sleep(0.01)
    refresher.schedule(_work)
    await asyncio.sleep(0.01)

    assert calls == 2


async def test_a_raising_work_still_clears_the_guard() -> None:
    async def _boom() -> None:
        msg = "background work failed"
        raise RuntimeError(msg)

    refresher = SingleFlightRefresh()
    refresher.schedule(_boom)
    await asyncio.sleep(0.01)

    assert refresher.running is False


@final
class _Playing:
    """What plays, as the test sets it, and how often a repaint was asked for."""

    def __init__(self, *albums: Album) -> None:
        self.albums = albums
        self.repaints = 0

    def __call__(self) -> tuple[Album, ...]:
        return self.albums

    def repaint(self) -> None:
        self.repaints += 1


@pytest.fixture
def quick_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retry after 20 ms, so a test need not wait a second."""
    monkeypatch.setattr(parts_refresh, "_RETRY_SECONDS", 0.02)


async def _until(done: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not done():
            await asyncio.sleep(0.005)


@pytest.mark.usefixtures("quick_retry")
class TestAFailedRead:
    """A read of the playing album's parts that failed is made again by itself."""

    @pytest.mark.parametrize("fault", [OSError("EMFILE"), ValueError("bad json")])
    async def test_it_is_shown_then_read_again_until_it_works(
        self, album_of: AlbumFactory, fault: Exception
    ) -> None:
        broken = album_of("aa11bb", on_disk=9, fails_with=fault)
        playing = _Playing(broken)
        refresher = PartsRefresher(playing, playing.repaint)

        refresher.schedule()
        await _until(lambda: refresher.state(broken.id) is PartsState.UNREADABLE)
        await _until(lambda: playing.repaints > 0)
        playing.albums = (album_of("aa11bb", on_disk=9),)
        await _until(lambda: refresher.state(broken.id) is PartsState.READ)

        assert len(refresher.get(broken.id)) == 9
        refresher.close()

    async def test_a_refused_reader_thread_is_started_again(
        self, album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        start = threading.Thread.start
        refused = 0

        def _refuse_twice(thread: threading.Thread) -> None:
            nonlocal refused
            if thread.name == "music-parts-cache" and refused < 2:
                refused += 1
                raise RuntimeError("can't start new thread")
            start(thread)

        monkeypatch.setattr(threading.Thread, "start", _refuse_twice)
        album = album_of("aa11bb", on_disk=9)
        playing = _Playing(album)
        refresher = PartsRefresher(playing, playing.repaint)

        refresher.schedule()
        await _until(lambda: refresher.state(album.id) is PartsState.READ)

        assert refused == 2
        refresher.close()

    async def test_it_is_logged_as_an_error_once_while_it_lasts(
        self, album_of: AlbumFactory, caplog: pytest.LogCaptureFixture
    ) -> None:
        reads = 0

        def _count() -> None:
            nonlocal reads
            reads += 1

        playing = _Playing(album_of("aa11bb", fails_with=OSError("EMFILE")))
        refresher = PartsRefresher(playing, _count)
        refresher.schedule()
        await _until(lambda: reads >= 3)
        refresher.close()

        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 1

    async def test_it_is_not_read_again_once_something_else_plays(
        self, album_of: AlbumFactory
    ) -> None:
        playing = _Playing(album_of("aa11bb", fails_with=OSError("EMFILE")))
        refresher = PartsRefresher(playing, playing.repaint)
        refresher.schedule()
        await _until(lambda: playing.repaints > 0)

        playing.albums = ()
        await asyncio.sleep(0.1)
        repaints = playing.repaints
        await asyncio.sleep(0.1)

        assert playing.repaints == repaints
        refresher.close()

    async def test_a_deleted_album_is_not_read_again(
        self, album_of: AlbumFactory
    ) -> None:
        gone = album_of("aa11bb", fails_with=LookupError("deleted"))
        playing = _Playing(gone)
        refresher = PartsRefresher(playing, playing.repaint)
        refresher.schedule()
        await _until(lambda: refresher.state(gone.id) is PartsState.DELETED)
        await _until(lambda: playing.repaints > 0)
        repaints = playing.repaints

        await asyncio.sleep(0.1)

        assert playing.repaints == repaints
        refresher.close()

    async def test_nothing_is_read_after_close(self, album_of: AlbumFactory) -> None:
        playing = _Playing(album_of("aa11bb", fails_with=OSError("EMFILE")))
        refresher = PartsRefresher(playing, playing.repaint)
        refresher.schedule()
        await _until(lambda: playing.repaints > 0)

        refresher.close()
        repaints = playing.repaints
        await asyncio.sleep(0.1)

        assert playing.repaints == repaints


async def test_an_album_the_catalog_has_dropped_counts_as_deleted(
    album_of: AlbumFactory,
) -> None:
    playing = _Playing()
    refresher = PartsRefresher(playing, playing.repaint)
    assert refresher.state(album_of("aa11bb").id) is PartsState.DELETED


async def test_a_bug_in_the_read_is_not_taken_for_a_bad_disk(
    album_of: AlbumFactory,
) -> None:
    album = album_of("aa11bb", fails_with=AttributeError("boom"))
    playing = _Playing(album)
    refresher = PartsRefresher(playing, playing.repaint)

    with pytest.raises(AttributeError, match="boom"):
        await refresher.refresh()

    assert refresher.state(album.id) is PartsState.UNREAD
    refresher.close()
