"""Tests for ReadWorker: one owned thread for reads that may never return."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from punt_vox.daemon.music_player.read_worker import ReadWorker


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


class TestThreadStart:
    async def test_a_failed_start_is_tried_again_and_leaves_no_read_behind(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _refuse(self: threading.Thread) -> None:
            raise RuntimeError("can't start new thread")

        worker = _worker()
        ran: list[str] = []
        with monkeypatch.context() as no_threads:
            no_threads.setattr(threading.Thread, "start", _refuse)
            with pytest.raises(RuntimeError, match="can't start new thread"):
                await worker.run(lambda: ran.append("first"))
        assert worker.stuck_since(0.0) is None

        await asyncio.wait_for(worker.run(lambda: ran.append("second")), timeout=5.0)

        assert ran == ["second"]
        assert worker.stuck_since(0.0) is None


class TestStuckSince:
    async def test_a_fresh_worker_is_idle(self) -> None:
        assert _worker().stuck_since(0.0) is None

    async def test_it_is_the_time_the_read_in_flight_was_asked_for(self) -> None:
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
            since = worker.stuck_since(0.0)
            assert since is not None
            assert before <= since <= time.monotonic()
            assert worker.stuck_since(60.0) is None  # not unfinished for that long
        finally:
            release.set()
            await task

    async def test_it_counts_from_the_request_not_from_when_the_thread_begins(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        thread_may_run = threading.Event()
        started = threading.Event()
        release = threading.Event()
        real_serve = ReadWorker._serve

        def _late_serve(self: ReadWorker) -> None:
            thread_may_run.wait(timeout=5.0)
            real_serve(self)

        def _block() -> None:
            started.set()
            release.wait(timeout=5.0)

        monkeypatch.setattr(ReadWorker, "_serve", _late_serve)
        worker = _worker()
        task = asyncio.ensure_future(worker.run(_block))
        await asyncio.sleep(0)  # let the task hand its read over
        waiting = worker.stuck_since(0.0)
        thread_may_run.set()
        try:
            assert await asyncio.to_thread(started.wait, 5.0)
            begun = worker.stuck_since(0.0)
        finally:
            release.set()
            await task

        assert waiting is not None
        assert (begun, worker.stuck_since(0.0)) == (waiting, None)

    async def test_it_moves_to_the_next_read_when_the_oldest_finishes(self) -> None:
        worker = _worker()
        release_first = threading.Event()
        release_second = threading.Event()

        def _first() -> None:
            release_first.wait(timeout=5.0)

        def _second() -> None:
            release_second.wait(timeout=5.0)

        first = asyncio.ensure_future(worker.run(_first))
        second = asyncio.ensure_future(worker.run(_second))
        await asyncio.sleep(0)  # let both tasks hand their reads over
        oldest = worker.stuck_since(0.0)

        release_first.set()
        await first
        next_oldest = worker.stuck_since(0.0)
        release_second.set()
        await second

        assert oldest is not None
        assert next_oldest is not None
        assert oldest < next_oldest
        assert worker.stuck_since(0.0) is None

    async def test_it_clears_when_the_read_fails(self) -> None:
        worker = _worker()

        def _boom() -> None:
            raise OSError("disk gone")

        with pytest.raises(OSError, match="disk gone"):
            await worker.run(_boom)

        assert worker.stuck_since(0.0) is None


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
    async def test_a_read_after_shutdown_returns_quietly_without_running(self) -> None:
        worker = _worker()
        worker.shutdown()
        ran: list[bool] = []

        await worker.run(lambda: ran.append(True))

        assert ran == []

    async def test_a_queued_read_is_released_not_left_hanging_at_shutdown(
        self,
    ) -> None:
        worker = _worker()
        started = threading.Event()
        release = threading.Event()

        def _block() -> None:
            started.set()
            release.wait(timeout=2.0)

        first = asyncio.ensure_future(worker.run(_block))
        await asyncio.to_thread(started.wait, 2.0)
        queued = asyncio.ensure_future(worker.run(lambda: None))
        await asyncio.sleep(0.01)

        worker.shutdown()
        release.set()
        await asyncio.wait_for(asyncio.gather(first, queued), timeout=2.0)

    async def test_the_idle_callback_is_not_called_after_shutdown(self) -> None:
        calls: list[bool] = []
        worker = ReadWorker("rw-test", lambda: calls.append(True))
        started = threading.Event()
        release = threading.Event()

        def _block() -> None:
            started.set()
            release.wait(timeout=2.0)

        task = asyncio.ensure_future(worker.run(_block))
        await asyncio.to_thread(started.wait, 2.0)

        worker.shutdown()
        release.set()
        await task
        await asyncio.sleep(0.05)

        assert calls == []


_HUNG_READER = """
import asyncio, threading
from punt_vox.daemon.music_player.read_worker import ReadWorker

async def main() -> None:
    worker = ReadWorker("hung", lambda: None)
    started = threading.Event()
    def hang() -> None:
        started.set()
        threading.Event().wait()

    task = asyncio.ensure_future(worker.run(hang))
    await asyncio.to_thread(started.wait, 5.0)
    worker.shutdown()
    task.cancel()

asyncio.run(main())
print("main-done")
"""


@pytest.mark.subprocess
def test_a_hung_read_cannot_keep_the_process_alive() -> None:
    src = Path(__file__).resolve().parents[2] / "src"
    env = {**os.environ, "PYTHONPATH": str(src)}

    done = subprocess.run(
        [sys.executable, "-c", _HUNG_READER],
        capture_output=True,
        text=True,
        timeout=20,
        env=env,
        check=False,
    )

    assert (done.returncode, done.stdout.strip()) == (0, "main-done")
