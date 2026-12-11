"""A scripted call never guards against echo: its audio is from files, not a room.

Echo matching and muting are for a live microphone that the speaker can reach.
The real-microphone behavior is covered at the call level
(``tests/voice_call/test_call_events.py``), because this tier has no microphone.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from .steps import (
    HangUp,
    SendAgentResponse,
    SendAudio,
    SendInterruption,
    SendUserTranscript,
    WaitForLogLine,
)
from .test_call_e2e import (
    _AGENT_PCM,
    _PLAYBACK_STARTED,
    _daemon_log,
    _log_path,
    _run_call,
    _script,
)

if TYPE_CHECKING:
    from pathlib import Path

    from .steps import Step

pytestmark = pytest.mark.call_e2e

_QUESTION = "Which worker would you like me to start on that?"


def _user_turns(status: dict[str, object]) -> list[dict[str, str]]:
    turns = cast("list[dict[str, str]]", status["transcript"])
    return [turn for turn in turns if turn["role"] == "user"]


def _echo_like_steps(log: Path) -> tuple[Step, ...]:
    """The agent asks, three transcripts repeat it, the server cuts in."""
    return (
        SendAgentResponse(_QUESTION, 1),
        SendAudio(_AGENT_PCM, 1),
        WaitForLogLine(log, _PLAYBACK_STARTED),
        *(SendUserTranscript(_QUESTION),) * 3,
        SendInterruption(1),
        HangUp(),
    )


def test_a_scripted_call_keeps_every_transcript_and_never_names_a_loop(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    agent, rest, run = asyncio.run(
        _run_call(voxd_env, _script(tmp_path), _echo_like_steps(_log_path(voxd_env)))
    )

    assert agent.fault is None
    assert rest.errors == []
    report = run.result.stdout + run.result.stderr
    assert run.result.returncode == 0, report
    assert len(_user_turns(run.status)) == 3, run.status
    assert not [m for m in agent.received if m.get("type") == "user_message"]
    daemon_log = _daemon_log(voxd_env)
    assert "Call echo loop" not in daemon_log
    assert "PCM flush at" in daemon_log
