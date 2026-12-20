"""ActiveCall waits for the connection and names a connect failure only if it is one."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast
from uuid import uuid4

from punt_vox.daemon.voice_call.active_call import ActiveCall
from punt_vox.daemon.voice_call.call import VoiceAgentCall
from punt_vox.daemon.voice_call.call_ending import CallEnding
from punt_vox.daemon.voice_call.call_outcome import CallOutcome


class _Call:
    """A call that never connects and records being marked failed."""

    def __init__(self) -> None:
        self.failures: list[str] = []

    async def connected(self) -> None:
        await asyncio.Event().wait()

    def mark_failed(self, error: str) -> None:
        self.failures.append(error)

    def cut_short(self) -> None:
        pass

    def outcome(self) -> CallOutcome:
        return CallOutcome("connecting", None, 0)

    def is_winding_down(self) -> bool:
        return False


async def _slow_to_close() -> None:
    """Take 0.3 s to wind up once cancelled, as a provider socket may."""
    try:
        await asyncio.sleep(60)
    except asyncio.CancelledError:
        await asyncio.sleep(0.3)
        raise


async def test_a_limit_that_fired_before_the_connect_deadline_is_not_a_connect_failure(
    tmp_path: Path,
) -> None:
    call = _Call()
    ending = CallEnding(
        cast("VoiceAgentCall", call), asyncio.create_task(_slow_to_close())
    )
    active = ActiveCall(uuid4(), cast("VoiceAgentCall", call), ending, tmp_path, "")
    ending.limit(0.05)
    await active.wait_connected(0.15)
    await asyncio.gather(ending.task, return_exceptions=True)
    assert call.failures == []
    assert ending.outcome().reason == "max-duration"


async def test_a_call_still_connecting_at_the_deadline_is_a_connect_failure(
    tmp_path: Path,
) -> None:
    call = _Call()
    ending = CallEnding(
        cast("VoiceAgentCall", call), asyncio.create_task(_slow_to_close())
    )
    active = ActiveCall(uuid4(), cast("VoiceAgentCall", call), ending, tmp_path, "")
    await active.wait_connected(0.05)
    assert call.failures == ["the ElevenLabs conversation did not connect"]
    assert ending.outcome().reason == "connect-timeout"
