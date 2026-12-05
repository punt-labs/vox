"""A scripted session call through a real voxd opens from the session's context."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.hook_context_client import HookContextClient

from .test_call_e2e import _AGENT_ENDS_STEPS, _run_call, _script

if TYPE_CHECKING:
    from collections.abc import Callable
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
    env: dict[str, str],
    tmp_path: Path,
    session: str | None,
    store: Callable[[], None] = _store_the_session,
) -> tuple[dict[str, object], str]:
    agent, rest, run = asyncio.run(
        _run_call(
            {**env, **({"CLAUDE_CODE_SESSION_ID": session} if session else {})},
            _script(tmp_path),
            _AGENT_ENDS_STEPS,
            before=store,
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
    assert _REPLY in first  # Where the work stands, from the last reply.
    assert _GOAL not in first  # Never the person's own prompt read back.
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
    assert "context:" not in report


# --- the window, a paste, a slash command and a failure, through the real call ---


def _sent(events: list[dict[str, object]]) -> Callable[[], None]:
    """Return a step that sends *events* to the running voxd, numbering them."""

    def send() -> None:
        for sequence, fields in enumerate(events, 1):
            event = {"session_id": _SESSION, "relay_seq": sequence, **fields}
            asyncio.run(HookContextClient.send_event(event))

    return send


def _prompt(text: str) -> dict[str, object]:
    return {"hook_event_name": "UserPromptSubmit", "prompt": text}


def _stop(text: str) -> dict[str, object]:
    return {"hook_event_name": "Stop", "last_assistant_message": text}


def _failure(error: str) -> dict[str, object]:
    return {
        "hook_event_name": "PostToolUseFailure",
        "tool_name": "Bash",
        "tool_input": {"command": "pytest"},
        "error": error,
    }


def _call(
    env: dict[str, str], tmp_path: Path, events: list[dict[str, object]]
) -> tuple[str, str, dict[str, object]]:
    """Place the session call; return its prompt, opener and the block's notes."""
    agent, _ = _initiation(env, tmp_path, _SESSION, _sent(events))
    prompt = cast("dict[str, str]", agent["prompt"])["prompt"]
    quoted = next(x for x in prompt.splitlines() if x.startswith('{"'))
    return prompt, str(agent["first_message"]), json.loads(quoted)


def test_the_call_prompt_carries_the_recent_exchanges_oldest_first(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    events: list[dict[str, object]] = []
    for n in range(1, 4):
        events += [_prompt(f"question {n} about ferries"), _stop(f"answer {n}")]
    _, _, notes = _call(voxd_env, tmp_path, events)
    assert notes["recent_exchanges"] == [
        {"user": f"question {n} about ferries", "assistant": f"answer {n}"}
        for n in range(1, 4)
    ]


def test_only_the_last_ten_exchanges_reach_the_call(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    events: list[dict[str, object]] = []
    for n in range(1, 15):
        events += [_prompt(f"q{n}"), _stop(f"a{n}")]
    _, _, notes = _call(voxd_env, tmp_path, events)
    turns = cast("list[dict[str, str]]", notes["recent_exchanges"])
    assert [t["user"] for t in turns] == [f"q{n}" for n in range(5, 15)]


def test_a_block_over_budget_keeps_the_newest_exchanges_and_says_what_it_cut(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    events: list[dict[str, object]] = []
    for n in range(10):
        events += [_prompt(f"{n}" + "p" * 400), _stop(f"{n}" + "a" * 700)]
    _, _, notes = _call(voxd_env, tmp_path, events)
    turns = cast("list[dict[str, str]]", notes["recent_exchanges"])
    assert 0 < len(turns) < 10
    assert turns[-1]["user"].startswith("9")
    assert "recent_exchanges" in cast("list[str]", notes["trimmed"])
    assert notes["goal"] == "9" + "p" * 400


def test_a_pasted_terminal_block_is_not_the_goal_or_the_opener(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    paste = (
        "<pasted_content id=7>jfreeman@keble vox % make check\n"
        "FAILED x</pasted_content>"
    )
    prompt, first, notes = _call(
        voxd_env,
        tmp_path,
        [_prompt("fix the importer"), _stop("Done."), _prompt(paste), _stop("I see.")],
    )
    assert notes["goal"] == "fix the importer"
    assert "fix the importer" not in first
    for spoken in (prompt, first):
        assert "pasted_content" not in spoken
        assert "keble" not in spoken
    turns = cast("list[dict[str, str]]", notes["recent_exchanges"])
    assert turns[-1]["user"] == "[pasted text omitted]"


def test_a_slash_command_is_never_the_goal_or_an_exchange(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    prompt, first, notes = _call(
        voxd_env,
        tmp_path,
        [_prompt("fix the importer"), _stop("Done."), _prompt("/vox:call")],
    )
    assert notes["goal"] == "fix the importer"
    assert "/vox:call" not in prompt
    assert "/vox:call" not in first


def test_a_failure_message_is_clipped_through_the_call(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    _, _, notes = _call(
        voxd_env, tmp_path, [_prompt("run it"), _failure("boom " + "e" * 900)]
    )
    failure = cast("dict[str, str]", notes["open_failure"])
    assert failure["tool"] == "Bash"
    assert failure["message"].startswith("boom ")
    assert len(failure["message"]) <= 301


def test_a_failure_message_that_holds_a_key_is_withheld_through_the_call(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    key = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2"
    prompt, _, notes = _call(
        voxd_env, tmp_path, [_prompt("run it"), _failure(f"auth failed: {key}")]
    )
    assert key not in prompt
    assert notes["open_failure"] == {"tool": "Bash", "message_withheld": "an API key"}


def test_a_failure_message_that_is_a_git_sha_is_kept_through_the_call(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    message = "fatal: bad object 4f2a9c1e7b3d5a8f0c6e2b9d1a7f4c3e8b5d0a92"
    _, _, notes = _call(voxd_env, tmp_path, [_prompt("run it"), _failure(message)])
    assert notes["open_failure"] == {"tool": "Bash", "message": message}


def test_an_exchange_holding_a_key_is_withheld_through_the_call_and_not_spoken(
    tmp_path: Path, voxd_env: dict[str, str]
) -> None:
    key = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2"
    prompt, first, notes = _call(
        voxd_env,
        tmp_path,
        [
            _prompt("fix the importer"),
            _stop("Done."),
            _prompt(f"use {key} for the api"),
            _stop(f"I stored {key}."),
        ],
    )
    assert key not in prompt
    assert key not in first
    turns = cast("list[dict[str, str]]", notes["recent_exchanges"])
    assert turns[-1] == {"user": "[withheld]", "assistant": "[withheld]"}
    assert notes["withheld"] == {
        "recent_exchanges": "an API key",
        "last_assistant_message": "an API key",
        "goal": "an API key",
    }
    assert "withheld" not in first
