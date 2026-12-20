"""RetireDesk serializes a worker's retires and finishes each of them."""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import cast

import pytest

from punt_vox.daemon.workers.retire_desk import RetireDesk
from punt_vox.daemon.workers.types import RetireReport


def _report(name: str) -> RetireReport:
    return cast("RetireReport", {"id": name})


async def test_a_workers_retires_run_one_at_a_time_in_order() -> None:
    desk = RetireDesk()
    log: list[str] = []
    gate = asyncio.Event()

    async def first() -> RetireReport:
        log.append("first start")
        await gate.wait()
        log.append("first end")
        return _report("first")

    async def second() -> RetireReport:
        log.append("second start")
        return _report("second")

    one = asyncio.ensure_future(desk.run("w", first))
    await asyncio.sleep(0)
    two = asyncio.ensure_future(desk.run("w", second))
    await asyncio.sleep(0.05)
    assert log == ["first start"]
    gate.set()

    assert (await one)["id"] == "first"
    assert (await two)["id"] == "second"
    assert log == ["first start", "first end", "second start"]


async def test_different_workers_retire_at_the_same_time() -> None:
    desk = RetireDesk()
    gate = asyncio.Event()
    started: list[str] = []

    async def retire(name: str) -> RetireReport:
        started.append(name)
        await gate.wait()
        return _report(name)

    tasks = [
        asyncio.ensure_future(desk.run(name, partial(retire, name)))
        for name in ("a", "b")
    ]
    await asyncio.sleep(0.05)
    assert sorted(started) == ["a", "b"]
    gate.set()
    await asyncio.gather(*tasks)


async def test_a_cancelled_reply_leaves_the_retire_finishing() -> None:
    desk = RetireDesk()
    gate = asyncio.Event()
    finished: list[str] = []

    async def retire() -> RetireReport:
        await gate.wait()
        finished.append("done")
        return _report("w")

    reply = asyncio.ensure_future(desk.run("w", retire))
    await asyncio.sleep(0.01)
    reply.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reply
    gate.set()
    await asyncio.sleep(0.05)

    assert finished == ["done"]


async def test_a_refusal_reaches_the_caller_without_a_log_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    desk = RetireDesk()

    async def refuse() -> RetireReport:
        raise ValueError("it holds uncommitted changes")

    with (
        pytest.raises(ValueError, match="uncommitted"),
        caplog.at_level(logging.WARNING),
    ):
        await desk.run("w", refuse)
    await asyncio.sleep(0)

    assert "A retire ended" not in caplog.text


async def test_any_other_failure_is_logged_with_its_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    desk = RetireDesk()

    async def break_() -> RetireReport:
        raise RuntimeError("disk gone")

    with pytest.raises(RuntimeError), caplog.at_level(logging.WARNING):
        await desk.run("w", break_)
    await asyncio.sleep(0)

    assert "A retire ended in RuntimeError" in caplog.text
