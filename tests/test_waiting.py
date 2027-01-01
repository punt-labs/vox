"""Tests for the harness that runs code beside a test."""

from __future__ import annotations

import asyncio

import pytest
from _waiting import running, until


async def _fail() -> None:
    raise ValueError("the real cause")


async def _end() -> None: ...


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
