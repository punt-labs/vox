"""CallEnding ends a call's task once, and names a reason only when it did."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.daemon.voice_call.call_ending import CallEnding
from punt_vox.daemon.voice_call.call_outcome import CallOutcome

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.call import VoiceAgentCall
    from punt_vox.daemon.voice_call.call_outcome import CallState
    from punt_vox.daemon.voice_call.end_reason import EndReason


class _Call:
    """The two questions CallEnding asks its call, answered as a test sets them."""

    def __init__(self, state: CallState, *, winding_down: bool = False) -> None:
        self.state: CallState = state
        self.winding_down = winding_down
        self.cut_short_calls = 0

    def cut_short(self) -> None:
        self.cut_short_calls += 1

    def outcome(self) -> CallOutcome:
        return CallOutcome(self.state, None, 0)

    def is_winding_down(self) -> bool:
        return self.winding_down


def _ending(
    state: CallState = "live", *, winding_down: bool = False, runs_s: float = 60.0
) -> CallEnding:
    call = cast("VoiceAgentCall", _Call(state, winding_down=winding_down))
    return CallEnding(call, asyncio.create_task(asyncio.sleep(runs_s)))


async def test_a_stop_cancels_the_task_and_is_the_reason() -> None:
    ending = _ending()
    await ending.cancel("stop")
    assert ending.task.cancelled()
    assert ending.outcome().reason == "stop"


async def test_the_first_reason_stays_when_a_second_one_arrives() -> None:
    ending = _ending()
    await ending.cancel("daemon-shutdown")
    await ending.cancel("stop")
    assert ending.outcome().reason == "daemon-shutdown"


async def test_a_reason_is_not_recorded_for_a_task_that_already_finished() -> None:
    ending = _ending(runs_s=0)
    await ending.task
    await ending.cancel("stop")
    assert ending.outcome().reason is None


async def test_the_limit_ends_a_call_that_is_not_winding_down() -> None:
    """An end_call acknowledgement with the conversation still open is not a close."""
    ending = _ending(winding_down=False)
    ending.limit(0.05)
    await asyncio.gather(ending.task, return_exceptions=True)
    assert ending.task.cancelled()
    assert ending.outcome().reason == "max-duration"


@pytest.mark.parametrize("reason", ["max-duration", "daemon-shutdown"])
async def test_a_call_whose_peer_closed_is_left_to_play_out(reason: EndReason) -> None:
    ending = _ending(winding_down=True, runs_s=0.2)
    if reason == "max-duration":
        ending.limit(0.05)
    else:
        await ending.cancel(reason)
    await asyncio.gather(ending.task, return_exceptions=True)
    assert not ending.task.cancelled()
    assert ending.outcome().reason is None


async def test_a_stop_still_cuts_short_a_call_playing_out_its_last_reply() -> None:
    ending = _ending(winding_down=True)
    await ending.cancel("stop")
    assert ending.task.cancelled()
    assert ending.outcome().reason == "stop"


@pytest.mark.parametrize("state", ["failed", "ended"])
@pytest.mark.parametrize("reason", ["stop", "max-duration", "daemon-shutdown"])
async def test_a_final_call_is_not_interrupted_in_its_cleanup(
    state: CallState, reason: EndReason
) -> None:
    ending = _ending(state, runs_s=0.2)
    await ending.cancel(reason)
    assert not ending.task.cancelled()
    assert ending.outcome().reason is None


@pytest.mark.parametrize(
    ("reason", "forgets_end_call"),
    [("max-duration", True), ("stop", False), ("daemon-shutdown", True)],
)
async def test_only_an_unasked_end_takes_the_end_from_the_agent(
    reason: EndReason, *, forgets_end_call: bool
) -> None:
    call = _Call("live")
    ending = CallEnding(
        cast("VoiceAgentCall", call), asyncio.create_task(asyncio.sleep(60))
    )
    if reason == "max-duration":
        ending.limit(0.05)
    else:
        await ending.cancel(reason)
    await asyncio.gather(ending.task, return_exceptions=True)
    assert call.cut_short_calls == (1 if forgets_end_call else 0)


async def test_a_connect_timeout_cancels_a_call_already_marked_failed() -> None:
    """The call is marked failed first: it never connected, and the task goes."""
    ending = _ending("failed")
    await ending.cancel("connect-timeout")
    assert ending.task.cancelled()
    assert ending.outcome().reason == "connect-timeout"
