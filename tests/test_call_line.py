"""The call line reports whether a voice call is live, and logs what it turns away."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import uuid4

import pytest

from punt_vox.voxd.call_line import CallLine
from punt_vox.voxd.voice_call.active_call import ActiveCall

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.call import VoiceAgentCall


def _active(task: asyncio.Task[None]) -> ActiveCall:
    call = cast("VoiceAgentCall", object())  # The line never touches the call.
    return ActiveCall(uuid4(), call, task, Path("trace"), "plain")


def test_a_line_that_never_carried_a_call_is_not_live() -> None:
    assert not CallLine().live


@pytest.mark.asyncio
async def test_the_line_is_live_while_the_attached_call_runs() -> None:
    release = asyncio.Event()
    task = asyncio.create_task(release.wait())
    line = CallLine()
    line.attach(_active(cast("asyncio.Task[None]", task)))
    try:
        assert line.live
    finally:
        release.set()
        await task


@pytest.mark.asyncio
async def test_the_line_is_idle_once_the_attached_call_ends() -> None:
    task = asyncio.create_task(asyncio.sleep(0))
    line = CallLine()
    line.attach(_active(cast("asyncio.Task[None]", task)))
    await task
    assert not line.live


@pytest.mark.asyncio
async def test_a_live_line_declines_and_says_what_it_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    release = asyncio.Event()
    task = asyncio.create_task(release.wait())
    line = CallLine()
    line.attach(_active(cast("asyncio.Task[None]", task)))
    try:
        with caplog.at_level(logging.INFO, logger="punt_vox.voxd.call_line"):
            declined = line.declines("chime", "done")
    finally:
        release.set()
        await task
    assert declined
    assert "Dropped chime done: a voice call is live" in caplog.text


def test_an_idle_line_does_not_decline_or_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="punt_vox.voxd.call_line"):
        declined = CallLine().declines("chime", "done")
    assert not declined
    assert caplog.text == ""
