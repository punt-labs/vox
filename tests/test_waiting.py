"""Tests for the harness that runs code beside a test."""

from __future__ import annotations

import asyncio
import gc
import time
from contextlib import suppress

import pytest
from _waiting import running, until


async def _fail() -> None:
    raise ValueError("the real cause")


async def _end() -> None: ...


async def test_a_wait_in_vain_says_what_it_waited_for() -> None:
    shown: list[str] = []
    with pytest.raises(AssertionError) as failed:
        await until(lambda: shown == ["the window"], within_s=0.05)
    assert "waited 0.05 seconds in vain" in str(failed.value)
    assert 'lambda: shown == ["the window"]' in str(failed.value)


async def test_a_wait_in_vain_names_a_condition_that_is_a_method() -> None:
    with pytest.raises(AssertionError, match=r"in vain for .*Event\.is_set"):
        await until(asyncio.Event().is_set, within_s=0.05)


async def test_a_timeout_inside_the_condition_is_not_taken_for_the_end_of_it() -> None:
    def done() -> bool:
        raise TimeoutError("the real cause")

    with pytest.raises(TimeoutError, match="the real cause"):
        await until(done)


async def test_the_fault_that_ended_the_code_is_what_the_test_fails_with() -> None:
    with pytest.raises(ValueError, match="the real cause"):
        async with running(_fail()):
            await until(lambda: False, within_s=0.05)


async def test_code_that_ended_by_itself_fails_the_test() -> None:
    with pytest.raises(AssertionError, match="ended before the test"):
        async with running(_end()):
            await asyncio.sleep(0.01)


async def test_code_that_still_runs_is_stopped() -> None:
    stopped = asyncio.Event()

    async def serve() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async with running(serve()):
        await asyncio.sleep(0.01)
    assert stopped.is_set()


async def _ignore_cancels(until_s: float) -> None:
    while time.monotonic() < until_s:
        with suppress(asyncio.CancelledError):
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("in_a_group", [False, True])
async def test_code_that_loses_a_cancel_is_cancelled_again(in_a_group: bool) -> None:
    lost = asyncio.Event()

    async def serve() -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            lost.set()
        await asyncio.Event().wait()

    async def serve_in_a_group() -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(serve())

    work = serve_in_a_group() if in_a_group else serve()
    async with running(work, stops_within_s=10.0):
        await asyncio.sleep(0.01)
    assert lost.is_set()


async def test_a_task_of_the_test_itself_is_not_cancelled() -> None:
    async def serve() -> None:
        with suppress(asyncio.CancelledError):
            await asyncio.Event().wait()
        await asyncio.Event().wait()

    async with running(serve()):
        own = asyncio.create_task(asyncio.Event().wait())
        await asyncio.sleep(0.01)
    assert not own.cancelling()
    own.cancel()


async def test_a_fault_while_the_code_is_stopped_is_what_the_test_fails_with() -> None:
    async def serve() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            await _fail()

    with pytest.raises(ValueError, match="the real cause"):
        async with running(serve()):
            await asyncio.sleep(0.01)


def test_code_that_never_stops_fails_its_own_test_and_no_other(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gives_up = time.monotonic() + 5.0

    async def serve() -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(_ignore_cancels(gives_up))

    async def block() -> None:
        async with running(serve(), stops_within_s=0.05):
            await asyncio.sleep(0.01)

    with pytest.raises(AssertionError, match=r"still ran 0\.05 seconds after"):
        asyncio.run(block())
    assert time.monotonic() < gives_up, "the loop waited for the code"
    gc.collect()
    assert not caplog.messages, "a later test would find this in its log"


def test_code_that_never_stops_does_not_replace_the_error_of_the_test() -> None:
    gives_up = time.monotonic() + 5.0

    async def block() -> None:
        async with running(_ignore_cancels(gives_up), stops_within_s=0.05):
            await asyncio.sleep(0.01)
            raise KeyError("the test's own error")

    with pytest.raises(KeyError, match="the test's own error") as failed:
        asyncio.run(block())
    assert time.monotonic() < gives_up, "the loop waited for the code"
    assert "still ran 0.05 seconds after" in "".join(failed.value.__notes__)


async def test_a_fault_while_the_code_is_stopped_is_told_beside_the_error() -> None:
    async def serve() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            await _fail()

    with pytest.raises(KeyError, match="the test's own error") as failed:
        async with running(serve()):
            await asyncio.sleep(0.01)
            raise KeyError("the test's own error")
    assert "ValueError: the real cause" in "".join(failed.value.__notes__)
