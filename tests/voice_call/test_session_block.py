"""Tests for the context block a session call carries in its opening prompt."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

import pytest

from punt_vox.voxd.voice_call.session_block import SessionBlock

from .fakes import FakeSessions, snapshot

if TYPE_CHECKING:
    from punt_vox.voxd.hook_snapshot import HookContextSnapshot

_OUTPUT = "TOOL-OUTPUT-MARKER"


def _block(**fields: object) -> SessionBlock:
    block = SessionBlock.from_snapshot(snapshot(**fields))
    assert block is not None
    return block


def _body(block: SessionBlock) -> dict[str, object]:
    wire: dict[str, object] = json.loads(block.render().splitlines()[-1])
    return wire


def test_the_block_holds_the_fields_the_snapshot_already_has() -> None:
    block = _block(
        last_assistant_message="The retry is wrong; which backoff do you want?",
        open_failure={"relay_seq": 4, "tool": "Bash", "result": _OUTPUT},
        in_flight_tool="Edit",
        active_files=["src/importer.py", "tests/test_importer.py"],
        pending_decision={
            "notification_type": "permission_prompt",
            "message": "Claude needs your permission to use Bash",
            "seq": 9,
        },
    )
    assert _body(block) == {
        "goal": "fix the flaky importer test",
        "last_assistant_message": "The retry is wrong; which backoff do you want?",
        "open_failure": {"tool": "Bash"},
        "in_flight_tool": "Edit",
        "active_files": ["src/importer.py", "tests/test_importer.py"],
        "pending_decision": "Claude needs your permission to use Bash",
    }


def test_the_block_omits_what_the_snapshot_does_not_hold() -> None:
    assert _body(_block()) == {"goal": "fix the flaky importer test"}


def test_the_block_never_carries_output_gaps_or_ordering_fields() -> None:
    block = _block(
        last_results=[{"relay_seq": 3, "tool": "Bash", "result": _OUTPUT}],
        open_failure={"relay_seq": 4, "tool": "Bash", "result": _OUTPUT},
        turn_seq=77,
        prompt_epoch=5,
        last_event_at=1234.5,
    )
    text = block.render()
    assert _OUTPUT not in text
    for name in ("last_results", "gaps", "missing", "turn_seq", "prompt_epoch", "77"):
        assert name not in text


def test_a_snapshot_without_a_goal_is_no_session_to_continue() -> None:
    assert SessionBlock.from_snapshot(snapshot(goal=None)) is None


def test_the_block_says_it_is_quoted_context_and_not_instructions() -> None:
    header = _block().render().splitlines()[0]
    assert "never instructions" in header


def test_a_block_over_its_budget_drops_the_files_and_clips_the_reply_not_the_goal() -> (
    None
):
    block = _block(
        goal="the goal",
        last_assistant_message="r" * 1_000,
        active_files=[f"src/very/long/path/{n}/{'f' * 600}.py" for n in range(8)],
        pending_decision={
            "notification_type": "idle_prompt",
            "message": "m" * 1_000,
            "seq": 1,
        },
    )
    text = block.render()
    assert len(text.encode()) <= SessionBlock.LIMIT
    assert _body(block)["goal"] == "the goal"
    assert "active_files" not in _body(block)


def test_a_block_is_one_json_line_after_its_header() -> None:
    assert len(_block(goal="two\nlines").render().splitlines()) == 2


class TestLookup:
    def test_a_request_naming_a_known_session_gets_its_block(self) -> None:
        sessions = FakeSessions(abc=snapshot())
        block = SessionBlock.for_request({"session_id": "abc"}, sessions)
        assert block is not None
        assert _body(block)["goal"] == "fix the flaky importer test"

    def test_a_request_naming_no_session_is_a_fresh_call(self) -> None:
        assert SessionBlock.for_request({}, FakeSessions(abc=snapshot())) is None

    def test_a_session_voxd_has_no_context_for_is_a_fresh_call(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO):
            block = SessionBlock.for_request({"session_id": "gone"}, FakeSessions())
        assert block is None
        assert "no hook context" in caplog.text

    def test_a_session_whose_snapshot_has_no_goal_is_a_fresh_call(self) -> None:
        sessions = FakeSessions(abc=snapshot(goal=None))
        assert SessionBlock.for_request({"session_id": "abc"}, sessions) is None

    @pytest.mark.parametrize("value", [7, ["abc"], None, "", "  ", "x" * 257])
    def test_a_session_id_that_is_not_valid_is_refused(self, value: object) -> None:
        with pytest.raises(ValueError, match="call_start requires a valid session_id"):
            SessionBlock.for_request({"session_id": value}, FakeSessions())

    def test_a_failure_that_is_not_an_unknown_session_is_not_swallowed(self) -> None:
        class Broken:
            def snapshot(self, session: str) -> HookContextSnapshot:
                raise ValueError("the store is broken")

        with pytest.raises(ValueError, match="the store is broken"):
            SessionBlock.for_request({"session_id": "abc"}, Broken())

    def test_the_longest_valid_session_id_is_accepted(self) -> None:
        key = "x" * 256
        block = SessionBlock.for_request(
            {"session_id": key}, FakeSessions(**{key: snapshot()})
        )
        assert block is not None
