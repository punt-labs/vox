"""What a tool answered becomes a trace note only when it is a real answer."""

from __future__ import annotations

import io
import json

import pytest

from punt_vox.daemon.voice_agent.events import ClientToolCall
from punt_vox.daemon.voice_agent.trace import EventTrace
from punt_vox.daemon.voice_call.tool_trace import ToolTrace


def _record(tool: str, result: str, **parameters: object) -> list[dict[str, object]]:
    stream = io.StringIO()
    ToolTrace(EventTrace(stream)).record(
        ClientToolCall("call-1", tool, parameters, expects_response=True), result
    )
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_a_started_worker_is_traced_by_id() -> None:
    rows = _record("start_worker", json.dumps({"worker_id": "abcd1234"}))
    assert [(r["type"], r["detail"]) for r in rows] == [
        ("worker_started", {"tool_call_id": "call-1", "worker_id": "abcd1234"})
    ]


def test_a_note_is_traced_by_kind_and_number_and_never_by_its_words() -> None:
    (row,) = _record(
        "note_handoff",
        json.dumps({"status": "recorded", "note": 2}),
        kind="instruction",
        text="private words",
        question="ferry",
        choice="B",
        supersedes=1,
    )
    assert row["type"] == "handoff_note"
    assert row["detail"] == {
        "tool_call_id": "call-1",
        "kind": "instruction",
        "note": 2,
    }


def test_a_start_with_no_worker_id_traces_no_worker() -> None:
    assert _record("start_worker", json.dumps({"worker_id": None})) == []
    assert _record("start_worker", json.dumps({"task": "x"})) == []


@pytest.mark.parametrize(
    "tool", ["start_worker", "worker_status", "steer_worker", "note_handoff"]
)
@pytest.mark.parametrize("result", ["[]", '"text"', "3", "null"])
def test_a_reply_that_is_not_an_object_traces_nothing_and_never_raises(
    tool: str, result: str
) -> None:
    assert _record(tool, result) == []


def test_other_tools_leave_no_note() -> None:
    assert _record("list_workers", "[]") == []
