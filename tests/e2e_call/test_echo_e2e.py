"""A call that hears its own voice: echoes are dropped and a loop is broken."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from .steps import (
    HangUp,
    MarkAudioChunks,
    PauseFor,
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
    _StreamClose,
)

if TYPE_CHECKING:
    from pathlib import Path

    from .steps import Step

pytestmark = pytest.mark.call_e2e

_QUESTION = "Which worker would you like me to start on that?"
_HEARS_ITSELF = "Call echo loop: the agent heard itself"


def _user_turns(status: dict[str, object]) -> list[dict[str, str]]:
    turns = cast("list[dict[str, str]]", status["transcript"])
    return [turn for turn in turns if turn["role"] == "user"]


def _user_messages(received: list[dict[str, object]]) -> list[dict[str, object]]:
    return [message for message in received if message.get("type") == "user_message"]


def _echo_steps(log: Path) -> tuple[Step, ...]:
    """The agent asks, the mic hears the question's start, the server cuts in."""
    return (
        SendAgentResponse(_QUESTION, 1),
        SendAudio(_AGENT_PCM, 1),
        WaitForLogLine(log, _PLAYBACK_STARTED),
        SendUserTranscript("Which worker would you-"),
        SendInterruption(1),
        HangUp(),
    )


def _loop_steps(log: Path) -> tuple[Step, ...]:
    """Eight echoes of one utterance; the daemon speaks up after the third."""
    echo: tuple[Step, ...] = (
        SendAgentResponse(_QUESTION, 1),
        SendUserTranscript(_QUESTION),
        SendInterruption(1),
    )
    return (
        SendAudio(_AGENT_PCM, 1),
        WaitForLogLine(log, _PLAYBACK_STARTED),
        *echo * 3,
        WaitForLogLine(log, _HEARS_ITSELF),
        MarkAudioChunks("noticed"),
        PauseFor(1.0),  # the agent is still speaking: the mic is not forwarded
        MarkAudioChunks("muted"),
        *echo * 5,
        HangUp(),
    )


def test_an_echo_of_the_agent_is_not_a_caller_turn_and_flushes_nothing(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    agent, rest, run = asyncio.run(
        _run_call(voxd_env, _script(tmp_path), _echo_steps(_log_path(voxd_env)))
    )

    assert agent.fault is None
    assert rest.errors == []
    report = run.result.stdout + run.result.stderr
    assert run.result.returncode == 0, report
    assert _user_turns(run.status) == [], run.status
    daemon_log = _daemon_log(voxd_env)
    assert "PCM flush at" not in daemon_log
    assert not _StreamClose.last(daemon_log).interrupted


def test_eight_echoes_of_one_utterance_break_the_loop_after_the_third(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    agent, rest, run = asyncio.run(
        _run_call(voxd_env, _script(tmp_path), _loop_steps(_log_path(voxd_env)))
    )

    assert agent.fault is None
    assert agent.cut_short is None
    assert rest.errors == []
    report = run.result.stdout + run.result.stderr
    assert run.result.returncode == 0, report
    assert _user_turns(run.status) == [], run.status
    assert len(_user_messages(agent.received)) == 1, agent.received
    assert _daemon_log(voxd_env).count(_HEARS_ITSELF) == 1
    # A second of silence is 50 chunks; none, bar one already in flight, reach
    # the agent while it speaks over the open microphone.
    muted = agent.marks["muted"] - agent.marks["noticed"]
    assert muted <= 1, agent.marks
