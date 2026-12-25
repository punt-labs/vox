"""CallerStamp writes the caller into a mic call, and grants nothing."""

from __future__ import annotations

import json
from typing import cast

import pytest

from punt_vox.plugins.claude_code.caller_stamp import CallerStamp


def _no_main() -> str:
    msg = "CLAUDE_PID is absent"
    raise ValueError(msg)


def _answer(payload: dict[str, object]) -> dict[str, object]:
    answer = CallerStamp(payload, lambda: "4242").answer()
    return cast("dict[str, object]", answer["hookSpecificOutput"])


_CALL: dict[str, object] = {
    "session_id": "s1",
    "cwd": "/work/a",
    "tool_input": {"mood": "calm"},
}


@pytest.mark.parametrize(
    ("extra", "agent"),
    [
        ({}, "4242"),
        ({"agent_type": "rmh"}, "4242"),
        ({"agent_id": "a7", "agent_type": "rmh"}, "a7"),
    ],
    ids=["main-thread", "named-main-thread", "subagent"],
)
def test_it_names_the_session_and_the_agent(extra: dict[str, str], agent: str) -> None:
    assert _answer({**_CALL, **extra}) == {
        "hookEventName": "PreToolUse",
        "updatedInput": {
            "mood": "calm",
            "_caller": {"session_id": "s1", "agent_id": agent, "cwd": "/work/a"},
        },
    }


def test_a_caller_the_model_wrote_is_overwritten() -> None:
    forged = {"mood": "calm", "_caller": {"session_id": "other", "agent_id": "1"}}
    answer = _answer({**_CALL, "tool_input": forged})
    assert cast("dict[str, object]", answer["updatedInput"])["_caller"] == {
        "session_id": "s1",
        "agent_id": "4242",
        "cwd": "/work/a",
    }


@pytest.mark.parametrize("session", [None, "", "a/b"])
def test_with_no_usable_session_the_call_names_none(session: object) -> None:
    forged = {"_caller": {"session_id": "other", "agent_id": "1"}}
    answer = _answer({"session_id": session, "cwd": "/work/a", "tool_input": forged})
    assert answer == {"hookEventName": "PreToolUse", "updatedInput": {}}


@pytest.mark.parametrize("cwd", [None, "", "work/a", 3])
def test_with_no_usable_directory_the_call_names_none(cwd: object) -> None:
    assert _answer({**_CALL, "cwd": cwd}) == {
        "hookEventName": "PreToolUse",
        "updatedInput": {"mood": "calm"},
    }


def test_with_no_main_process_the_call_names_none() -> None:
    answer = CallerStamp(_CALL, _no_main).answer()
    assert answer["hookSpecificOutput"] == {
        "hookEventName": "PreToolUse",
        "updatedInput": {"mood": "calm"},
    }


@pytest.mark.parametrize("payload", [{}, {"session_id": "s1", "tool_input": "x"}])
def test_an_unreadable_call_is_denied(payload: dict[str, object]) -> None:
    answer = _answer(payload)
    assert answer["permissionDecision"] == "deny"
    assert "updatedInput" not in answer


def test_it_never_allows_a_call() -> None:
    for payload in ({}, _CALL, {**_CALL, "agent_id": "a7"}):
        assert '"allow"' not in json.dumps(_answer(payload))
