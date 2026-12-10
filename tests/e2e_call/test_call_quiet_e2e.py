"""A live voice call keeps hook chimes and other speech out of the room.

A real voxd runs a scripted call against the fake agent. While the agent's
reply is playing, a client asks the daemon for a chime and for speech. Both
must be dropped, the daemon must say so in its log, and neither may reach the
playback path.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from punt_vox import VoxError
from punt_vox.client_sync import VoxClientSync
from punt_vox.types_synthesis import SynthesisSpec

from .steps import (
    HangUp,
    SendAgentResponse,
    SendAudio,
    SendUserTranscript,
    WaitForLogLine,
)
from .test_call_e2e import (
    _AGENT_PCM,
    _PLAYBACK_STARTED,
    _daemon_log,
    _log_contains,
    _log_path,
    _run_call,
    _script,
)

if TYPE_CHECKING:
    from pathlib import Path

    from .steps import Step

pytestmark = pytest.mark.call_e2e

_PLAYBACK_WAIT_S = 30.0
_REPLY_WAIT_S = 10.0
_DROPPED_CHIME = "Dropped chime done"
_DROPPED_SPEECH = "Dropped speech"


def _held_open_steps(log: Path) -> tuple[Step, ...]:
    """Play a reply, then hold the call open until both drops are logged.

    The agent hangs up only after the daemon has logged both requests as
    dropped, so each request provably arrived while the call was live.
    """
    return (
        SendUserTranscript("please add a greeting"),
        SendAgentResponse("Starting a worker on that now.", 1),
        SendAudio(_AGENT_PCM, 1),
        WaitForLogLine(log, _PLAYBACK_STARTED),
        WaitForLogLine(log, _DROPPED_CHIME),
        WaitForLogLine(log, _DROPPED_SPEECH),
        HangUp(),
    )


def _ask_mid_call(env: dict[str, str]) -> list[BaseException]:
    """Request a chime and speech once the agent's reply is playing.

    Returns what the daemon refused with: an empty list when both requests
    were answered. The requests are bounded so a daemon that queues them
    behind the call fails here instead of hanging the test.
    """
    failures: list[BaseException] = []
    if not _log_contains(_log_path(env), _PLAYBACK_STARTED, timeout_s=_PLAYBACK_WAIT_S):
        return [TimeoutError("the call's reply never started playing")]
    vox = VoxClientSync()
    for ask in (
        lambda: vox.chime("done"),
        lambda: vox.synthesize(
            "build finished", SynthesisSpec(provider="espeak"), timeout=_REPLY_WAIT_S
        ),
    ):
        try:
            ask()
        except (VoxError, TimeoutError) as exc:  # What the daemon answered.
            failures.append(exc)
    return failures


def test_a_chime_and_speech_requested_mid_call_are_dropped_and_logged(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    """Neither a chime nor speech reaches playback while the call is live."""

    async def scenario() -> list[BaseException]:
        _, failures = await asyncio.gather(
            _run_call(
                voxd_env, _script(tmp_path), _held_open_steps(_log_path(voxd_env))
            ),
            asyncio.to_thread(_ask_mid_call, voxd_env),
        )
        return failures

    failures = asyncio.run(scenario())

    daemon_log = _daemon_log(voxd_env)
    assert failures == []
    assert _DROPPED_CHIME in daemon_log
    assert _DROPPED_SPEECH in daemon_log
    assert "played chime" not in daemon_log
    assert "Synthesize: id=" not in daemon_log
    assert daemon_log.count(_PLAYBACK_STARTED) == 1
