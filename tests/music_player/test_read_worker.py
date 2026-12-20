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
