"""Tests for ReadWorker: one owned thread for reads that may never return."""

from __future__ import annotations

import asyncio
import threading

import pytest

from punt_vox.voxd.music_player.read_worker import ReadWorker


class TestRun:
    async def test_it_runs_the_read_on_its_own_thread(self) -> None:
        seen: list[str] = []

        await ReadWorker("rw-test").run(
            lambda: seen.append(threading.current_thread().name)
        )

        assert seen[0].startswith("rw-test")

    async def test_a_failing_read_propagates(self) -> None:
        def _boom() -> None:
            raise OSError("disk gone")

        with pytest.raises(OSError, match="disk gone"):
            await ReadWorker("rw-test").run(_boom)


class TestIsStuck:
    async def test_a_fresh_worker_is_not_stuck(self) -> None:
        assert not ReadWorker("rw-test").is_stuck()

    async def test_an_abandoned_read_that_is_still_running_is_stuck(self) -> None:
        worker = ReadWorker("rw-test")
        started = threading.Event()
        release = threading.Event()

        def _block() -> None:
            started.set()
            release.wait(timeout=2.0)

        task = asyncio.ensure_future(worker.run(_block))
        await asyncio.to_thread(started.wait, 2.0)
        worker.abandon()
        try:
            assert worker.is_stuck()
        finally:
            release.set()
            await task

    async def test_an_abandoned_read_that_returned_frees_the_worker(self) -> None:
        worker = ReadWorker("rw-test")
        await worker.run(lambda: None)
        worker.abandon()

        assert not worker.is_stuck()
