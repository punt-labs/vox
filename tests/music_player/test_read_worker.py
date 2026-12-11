"""Tests for ReadWorker: one owned thread for reads that may never return."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from punt_vox.voxd.music_player.read_worker import ReadWorker


def _worker() -> ReadWorker:
    return ReadWorker("rw-test", lambda: None)


class TestRun:
    async def test_it_runs_the_read_on_its_own_thread(self) -> None:
        seen: list[str] = []

        await _worker().run(lambda: seen.append(threading.current_thread().name))

        assert seen[0].startswith("rw-test")

    async def test_a_failing_read_propagates(self) -> None:
        def _boom() -> None:
            raise OSError("disk gone")

        with pytest.raises(OSError, match="disk gone"):
            await _worker().run(_boom)


class TestBusySince:
    async def test_a_fresh_worker_is_idle(self) -> None:
        assert _worker().busy_since is None

    async def test_it_is_the_start_time_of_the_read_in_flight(self) -> None:
        worker = _worker()
        started = threading.Event()
        release = threading.Event()

        def _block() -> None:
            started.set()
            release.wait(timeout=2.0)

        before = time.monotonic()
        task = asyncio.ensure_future(worker.run(_block))
        await asyncio.to_thread(started.wait, 2.0)
        try:
            assert worker.busy_since is not None
            assert before <= worker.busy_since <= time.monotonic()
        finally:
            release.set()
            await task

    async def test_it_clears_when_the_read_fails(self) -> None:
        worker = _worker()

        def _boom() -> None:
            raise OSError("disk gone")

        with pytest.raises(OSError, match="disk gone"):
            await worker.run(_boom)

        assert worker.busy_since is None


class TestOnIdle:
    async def test_it_is_called_on_the_submitting_thread_after_the_read(self) -> None:
        calls: list[threading.Thread] = []
        done = asyncio.Event()

        def _idle() -> None:
            calls.append(threading.current_thread())
            done.set()

        await ReadWorker("rw-test", _idle).run(lambda: None)
        await asyncio.wait_for(done.wait(), timeout=2.0)

        assert calls == [threading.current_thread()]


class TestShutdown:
    async def test_a_read_after_shutdown_is_refused(self) -> None:
        worker = _worker()
        worker.shutdown()

        with pytest.raises(RuntimeError):
            await worker.run(lambda: None)
