"""The call line reports whether a voice call is live, and logs what it drops."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import uuid4

import pytest

from punt_vox.daemon.call_line import CallLine
from punt_vox.daemon.voice_call.active_call import ActiveCall
from punt_vox.daemon.voice_call.call_ending import CallEnding

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from punt_vox.daemon.voice_call.call import VoiceAgentCall

_LOGGER = "punt_vox.daemon.call_line"


def active_call(task: asyncio.Task[None]) -> ActiveCall:
    """Return a call handle over ``task``; the line only reads its liveness."""
    call = cast("VoiceAgentCall", object())
    return ActiveCall(uuid4(), call, CallEnding(call, task), Path("trace"), "plain")


@asynccontextmanager
async def live_call(line: CallLine) -> AsyncGenerator[None]:
    """Attach a running call to ``line`` and end it on exit."""
    release = asyncio.Event()
    task = asyncio.create_task(release.wait())
    line.attach(active_call(cast("asyncio.Task[None]", task)))
    try:
        yield
    finally:
        release.set()
        await task


async def ended_call(line: CallLine) -> None:
    """Attach a call that has already ended to ``line``."""
    task = asyncio.create_task(asyncio.sleep(0))
    line.attach(active_call(task))
    await task


def test_a_line_that_never_carried_a_call_is_not_live() -> None:
    assert not CallLine().live


@pytest.mark.asyncio
async def test_the_line_is_live_while_the_attached_call_runs() -> None:
    line = CallLine()
    async with live_call(line):
        assert line.live


@pytest.mark.asyncio
async def test_the_line_is_idle_once_the_attached_call_ends() -> None:
    line = CallLine()
    await ended_call(line)
    assert not line.live


def test_the_declined_reply_is_a_done_frame_that_names_the_call() -> None:
    assert CallLine.declined_reply() == {"type": "done", "dropped": "voice_call"}


@pytest.mark.asyncio
async def test_a_live_line_declines_and_says_what_it_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    line = CallLine()
    async with live_call(line):
        with caplog.at_level(logging.INFO, logger=_LOGGER):
            declined = line.admit().declined("chime", "done")
    assert declined
    assert "Dropped chime done: a voice call is live (call 1)" in caplog.text


def test_an_idle_line_does_not_decline_or_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        declined = CallLine().admit().declined("chime", "done")
    assert not declined
    assert caplog.text == ""


@pytest.mark.asyncio
async def test_a_request_admitted_before_a_call_is_dropped_after_it_ended(
    caplog: pytest.LogCaptureFixture,
) -> None:
    line = CallLine()
    admission = line.admit()
    await ended_call(line)
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        declined = admission.declined("speech", "direct play")
    assert declined
    assert "a voice call began after it was admitted" in caplog.text


@pytest.mark.asyncio
async def test_a_request_admitted_after_the_call_ended_is_not_dropped() -> None:
    line = CallLine()
    await ended_call(line)
    assert not line.admit().declined("chime", "done")


@pytest.mark.asyncio
async def test_the_first_drop_of_each_call_is_a_warning_and_the_rest_are_info(
    caplog: pytest.LogCaptureFixture,
) -> None:
    line = CallLine()
    levels: list[list[int]] = []
    for _ in range(2):
        async with live_call(line):
            caplog.clear()
            with caplog.at_level(logging.INFO, logger=_LOGGER):
                line.admit().declined("chime", "done")
                line.admit().declined("chime", "done")
            levels.append([r.levelno for r in caplog.records])
    assert levels == [[logging.WARNING, logging.INFO]] * 2
