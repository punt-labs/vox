"""Following a briefed call to its sealed handoff, and ``vox call handoff``."""

from __future__ import annotations

import json
import re
from unittest.mock import AsyncMock, patch

import pytest
from typer.testing import CliRunner, Result

from punt_vox.client_errors import VoxdProtocolError
from punt_vox.commands.call import CallCli
from punt_vox.daemon_control import DaemonControl

runner = CliRunner(env={"COLUMNS": "200"})
_ANSI = re.compile(r"\x1b\[[0-9;]*m")

_SEALED: dict[str, object] = {
    "call_id": "abc",
    "status": "complete",
    "partial_reason": None,
    "answers": [
        {
            "question": "db",
            "ask": "Which?",
            "options": [{"id": "A", "text": "Postgres"}],
            "choice": "A",
            "said": "Postgres, for sure",
        }
    ],
    "decisions": ["Run nightly"],
    "instructions": [],
    "unresolved": [{"question": "retry", "ask": "How many?", "why": "deferred"}],
}
_COLLECTING: dict[str, object] = {"call_id": "abc", "status": "collecting"}


def _ended(handoff: object = None) -> dict[str, object]:
    status: dict[str, object] = {
        "state": "ended",
        "call_id": "abc",
        "ended_by": "agent",
        "transcript": [{"role": "agent", "text": "Bye."}],
        "tool_calls": [],
        "trace": "/tmp/call.jsonl",
    }
    if handoff is not None:
        status["handoff"] = handoff
    return status


class _Voxd:
    def __init__(self, *replies: object) -> None:
        self.replies = list(replies)
        self.sent: list[tuple[str, dict[str, object]]] = []

    async def request(
        self, operation: str, *, timeout: float, **fields: object
    ) -> object:
        self.sent.append((operation, fields))
        reply = self.replies[0]
        if len(self.replies) > 1:
            self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def count(self, operation: str) -> int:
        return sum(1 for op, _ in self.sent if op == operation)


def _run(voxd: _Voxd, *args: str) -> Result:
    with (
        patch.object(DaemonControl, "request", side_effect=voxd.request),
        patch("asyncio.sleep", AsyncMock()),
    ):
        return runner.invoke(CallCli.build_app(), list(args))


def test_a_briefed_call_is_followed_until_its_handoff_is_sealed() -> None:
    voxd = _Voxd(_ended(_COLLECTING), _ended(_COLLECTING), _ended(_SEALED))
    result = _run(voxd, "--headset", "--no-brief")
    assert result.exit_code == 0, result.output
    assert voxd.count("status") == 2
    assert result.output.splitlines()[-4:] == [
        "handoff: complete",
        "handoff answer db [A] Postgres, for sure",
        "handoff decision: Run nightly",
        "handoff unresolved retry (deferred): How many?",
    ]


def test_a_handoff_still_collecting_past_ten_seconds_prints_the_recovery_line() -> None:
    voxd = _Voxd(_ended(_COLLECTING))
    result = _run(voxd, "--headset")
    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-1] == (
        "handoff: unsealed (recover it with vox call handoff --call-id abc)"
    )
    assert 10.0 / 0.1 - 1 <= voxd.count("status") <= 10.0 / 0.1 + 1
    assert "handoff: complete" not in result.output
    assert "handoff: partial" not in result.output


def test_a_call_without_a_brief_is_not_followed_past_its_end() -> None:
    voxd = _Voxd(_ended())
    result = _run(voxd, "--headset")
    assert voxd.count("status") == 0
    assert not [x for x in result.output.splitlines() if x.startswith("handoff")]


def test_a_sealed_handoff_at_the_end_needs_no_further_polling() -> None:
    voxd = _Voxd(_ended(_SEALED))
    result = _run(voxd, "--headset")
    assert voxd.count("status") == 0
    assert "handoff: complete" in result.output


def test_the_handoff_verb_prints_the_sealed_handoff_for_the_named_call() -> None:
    voxd = _Voxd(_SEALED)
    result = _run(voxd, "handoff", "--call-id", "abc")
    assert result.exit_code == 0, result.output
    assert voxd.sent == [("handoff", {"call_id": "abc"})]
    assert result.output.splitlines()[0] == "handoff: complete"
    assert "handoff answer db [A] Postgres, for sure" in result.output


def test_the_handoff_verb_json_prints_the_wire_handoff() -> None:
    voxd = _Voxd(_SEALED)
    result = _run(voxd, "handoff", "--call-id", "abc", "--json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == _SEALED


def test_the_handoff_verb_waits_for_a_running_call_to_seal() -> None:
    voxd = _Voxd(_COLLECTING, _COLLECTING, _SEALED)
    result = _run(voxd, "handoff", "--call-id", "abc")
    assert result.exit_code == 0, result.output
    assert voxd.count("handoff") == 3
    assert result.output.splitlines()[0] == "handoff: complete"


def test_the_handoff_verb_gives_up_after_thirty_seconds_and_says_so() -> None:
    voxd = _Voxd(_COLLECTING)
    result = _run(voxd, "handoff", "--call-id", "abc")
    assert result.exit_code == 3, result.output
    assert result.output.strip() == "handoff: collecting (the call has not ended)"
    assert 30.0 / 0.5 <= voxd.count("handoff") <= 30.0 / 0.5 + 1


def test_a_handoff_still_collecting_after_the_wait_is_json_with_its_own_exit() -> None:
    result = _run(_Voxd(_COLLECTING), "handoff", "--call-id", "abc", "--json")
    assert result.exit_code == 3, result.output
    assert json.loads(result.output) == _COLLECTING


def test_a_partial_handoff_is_final_and_exits_zero() -> None:
    partial = {**_SEALED, "status": "partial", "partial_reason": "hung up"}
    result = _run(_Voxd(partial), "handoff", "--call-id", "abc")
    assert result.exit_code == 0, result.output


def test_the_handoff_verb_needs_the_call_id() -> None:
    result = _run(_Voxd(_SEALED), "handoff")
    assert result.exit_code == 2, result.output
    # CI forces colour, and rich then wraps the option name in escape codes.
    assert "--call-id" in _ANSI.sub("", result.output)


@pytest.mark.parametrize(
    "refusal",
    [
        "this call was started without a brief, so it has no handoff",
        "no handoff for call abc",
    ],
)
def test_a_daemon_refusal_prints_plainly_and_exits_one(refusal: str) -> None:
    result = _run(_Voxd(VoxdProtocolError(refusal)), "handoff", "--call-id", "abc")
    assert result.exit_code == 1
    assert refusal in result.output
    assert "Traceback" not in result.output


def test_an_old_daemon_without_the_route_says_to_upgrade_it() -> None:
    old = VoxdProtocolError("unknown message type: call_handoff")
    result = _run(_Voxd(old), "handoff", "--call-id", "abc")
    assert result.exit_code == 1
    assert "upgrade or restart voxd" in result.output


def test_the_handoff_verb_with_no_voxd_exits_one() -> None:
    from punt_vox.client_errors import VoxdConnectionError

    result = _run(
        _Voxd(VoxdConnectionError("not running")), "handoff", "--call-id", "x"
    )
    assert result.exit_code == 1
    assert "not running" in result.output
