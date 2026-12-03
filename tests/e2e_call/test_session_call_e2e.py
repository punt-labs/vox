"""A scripted session call through a real voxd opens from the session's context."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.hook_context_client import HookContextClient

from .test_call_e2e import _AGENT_ENDS_STEPS, _run_call, _script

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.call_e2e

_SESSION = "session-e2e-1"
# Strings the fake agent never speaks: they can only come from the stored events.
_GOAL = "migrate the harbor ferry importer to postgres"
_REPLY = "I need to know which backoff the retry should use"
_OUTPUT = "zyxw-tool-output-9912"


def _event(event: str, sequence: int, **fields: object) -> dict[str, object]:
    return {
        "session_id": _SESSION,
        "hook_event_name": event,
        "relay_seq": sequence,
        **fields,
    }


def _store_the_session() -> None:
    events = (
        _event("SessionStart", 1),
        _event("UserPromptSubmit", 2, prompt=_GOAL),
        _event(
            "PostToolUse",
            3,
            tool_name="Bash",
            tool_input={"command": "pytest"},
            tool_response={"stdout": _OUTPUT},
        ),
        _event("Stop", 4, last_assistant_message=_REPLY),
    )
    for event in events:
        asyncio.run(HookContextClient.send_event(event))


def _initiation(
    env: dict[str, str], tmp_path: Path, session: str | None
) -> tuple[dict[str, object], str]:
    agent, rest, run = asyncio.run(
        _run_call(
            {**env, **({"CLAUDE_CODE_SESSION_ID": session} if session else {})},
            _script(tmp_path),
            _AGENT_ENDS_STEPS,
            before=_store_the_session,
        )
    )
    assert agent.fault is None, agent.fault
    assert rest.errors == []
    assert run.result.returncode == 0, run.result.stdout + run.result.stderr
    override = cast(
        "dict[str, dict[str, object]]",
        agent.initiation["conversation_config_override"],
    )
    return override["agent"], run.result.stdout + run.result.stderr


def test_a_session_call_sends_the_block_and_opens_without_the_greeting(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    agent, report = _initiation(voxd_env, tmp_path, _SESSION)
    prompt = cast("dict[str, str]", agent["prompt"])["prompt"]
    first = str(agent["first_message"])
    assert _GOAL in prompt
    assert _REPLY in prompt
    assert _OUTPUT not in prompt
    assert prompt.startswith("You are the coding session")
    assert "Hi, it's Vox" not in first
    assert _GOAL in first
    assert "context: this session" in report.splitlines()


def test_a_call_with_the_variable_unset_keeps_the_greeting_and_the_persona(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    agent, report = _initiation(voxd_env, tmp_path, None)
    prompt = cast("dict[str, str]", agent["prompt"])["prompt"]
    first = str(agent["first_message"])
    assert _GOAL not in prompt
    assert prompt.startswith("You are Vox")
    assert first.startswith("Hi, it's Vox")
    assert (
        "context: none (the call was not placed from a session)" in report.splitlines()
    )
