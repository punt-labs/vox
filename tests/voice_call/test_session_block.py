"""Tests for the context block a session call carries in its opening prompt."""

from __future__ import annotations

import json

from punt_vox.voxd.voice_call.session_block import SessionBlock

from .fakes import snapshot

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


def test_a_snapshot_with_a_goal_no_decision_and_no_failure_only_is_empty() -> None:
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


def test_a_snapshot_holding_a_failure_alone_has_a_block() -> None:
    block = SessionBlock.from_snapshot(
        snapshot(
            goal=None, open_failure={"relay_seq": 1, "tool": "Bash", "result": "x"}
        )
    )
    assert block is not None
    assert "goal" not in _body(block)
