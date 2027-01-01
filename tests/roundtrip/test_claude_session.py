"""A missing vox tool call is reported with the evidence that explains it."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping

import pytest

from roundtrip.claude_session import ClaudeSession

_TOOL = "mcp__plugin_vox-dev_mic__rec"
_SERVER = "plugin:vox-dev:mic"


def _run(*events: Mapping[str, object]) -> subprocess.CompletedProcess[str]:
    stdout = "".join(json.dumps(event) + "\n" for event in events)
    return subprocess.CompletedProcess(["claude"], 0, stdout=stdout, stderr="")


def _init(status: str, tools: list[str]) -> dict[str, object]:
    return {
        "type": "system",
        "subtype": "init",
        "tools": tools,
        "mcp_servers": [{"name": _SERVER, "status": status}],
    }


def _assistant(*blocks: dict[str, object]) -> dict[str, object]:
    return {"type": "assistant", "message": {"content": list(blocks)}}


_DONE = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.0123,
}


def test_a_session_that_calls_the_tool_once_returns_its_cost() -> None:
    run = _run(
        _init("connected", [_TOOL]),
        _assistant({"type": "tool_use", "name": _TOOL}),
        _assistant({"type": "text", "text": "Done."}),
        _DONE,
    )
    assert ClaudeSession(run, "key").verified_cost(_TOOL) == pytest.approx(0.0123)


def test_a_session_that_calls_several_tools_has_a_cost_too() -> None:
    call = _assistant({"type": "tool_use", "name": _TOOL})
    run = _run(_init("connected", [_TOOL]), call, call, _DONE)
    assert ClaudeSession(run, "key").cost() == pytest.approx(0.0123)


def test_a_missing_call_reports_the_server_status_offer_and_reply() -> None:
    run = _run(
        _init("pending", []),
        _assistant({"type": "text", "text": "I have no recording tool available."}),
        _DONE,
    )
    with pytest.raises(pytest.fail.Exception) as failure:
        ClaudeSession(run, "key").verified_cost(_TOOL)
    report = str(failure.value)
    assert f"{_SERVER} was pending at session start" in report
    assert f"{_TOOL} was not offered" in report
    assert "I have no recording tool available." in report


def test_a_missing_call_with_the_tool_offered_says_so() -> None:
    run = _run(
        _init("connected", [_TOOL]),
        _assistant({"type": "text", "text": "Here is what I would call."}),
        _DONE,
    )
    with pytest.raises(pytest.fail.Exception) as failure:
        ClaudeSession(run, "key").verified_cost(_TOOL)
    report = str(failure.value)
    assert f"{_SERVER} was connected at session start" in report
    assert f"{_TOOL} was offered" in report
    assert "Here is what I would call." in report


def test_a_failed_session_reports_its_error_without_the_api_key() -> None:
    run = subprocess.CompletedProcess(
        ["claude"],
        1,
        stdout=json.dumps({**_DONE, "is_error": True, "result": "bad key sk-x"}),
        stderr="auth sk-x refused",
    )
    with pytest.raises(pytest.fail.Exception) as failure:
        ClaudeSession(run, "sk-x").verified_cost(_TOOL)
    report = str(failure.value)
    assert "exit 1" in report
    assert "sk-x" not in report
    assert "[redacted]" in report


def test_a_long_stderr_does_not_push_out_the_reason() -> None:
    run = subprocess.CompletedProcess(
        ["claude"],
        1,
        stdout=json.dumps({**_DONE, "is_error": True, "result": "invalid x-api-key"}),
        stderr="noise line\n" * 200,
    )
    with pytest.raises(pytest.fail.Exception) as failure:
        ClaudeSession(run, "sk-test").verified_cost(_TOOL)
    assert "invalid x-api-key" in str(failure.value)


def test_the_key_is_redacted_even_where_stderr_is_cut() -> None:
    key = "sk-ant-0123456789abcdef"
    # The cut keeps stderr's last 1500 characters; put the key across it.
    stderr = f"{key}{'x' * (1500 - len(key) // 2)}"
    run = subprocess.CompletedProcess(
        ["claude"], 1, stdout=json.dumps({**_DONE, "is_error": True}), stderr=stderr
    )
    with pytest.raises(pytest.fail.Exception) as failure:
        ClaudeSession(run, key).verified_cost(_TOOL)
    kept = key[len(stderr) - 1500 :]  # the key's tail that survives the cut
    assert kept
    assert kept not in str(failure.value)


def test_a_malformed_stream_is_reported_as_a_bounded_excerpt() -> None:
    stdout = "not json\n" + "z" * 5000 + "TAIL"
    run = subprocess.CompletedProcess(["claude"], 1, stdout=stdout, stderr="")
    with pytest.raises(pytest.fail.Exception) as failure:
        ClaudeSession(run, "sk-test").verified_cost(_TOOL)
    report = str(failure.value)
    assert "TAIL" in report
    assert len(report) < 2000


def test_the_key_is_redacted_even_where_the_reply_is_cut() -> None:
    key = "sk-ant-0123456789abcdef"
    # The report keeps the reply's last 1000 characters; put the key across it.
    reply = f"{key}{'y' * (1000 - len(key) // 2)}"
    run = _run(
        _init("connected", [_TOOL]),
        _assistant({"type": "text", "text": reply}),
        _DONE,
    )
    with pytest.raises(pytest.fail.Exception) as failure:
        ClaudeSession(run, key).verified_cost(_TOOL)
    kept = key[len(reply) - 1000 :]
    assert kept
    assert kept not in str(failure.value)
