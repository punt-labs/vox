"""Tests for the spoken opener of a session call."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.session_block import SessionBlock
from punt_vox.voxd.voice_call.session_greeting import SessionGreeting

from .fakes import snapshot


def _spoken(topic: str | None = None, **fields: object) -> str:
    block = SessionBlock.from_snapshot(snapshot(**fields))
    assert block is not None
    return SessionGreeting(block, topic=topic).spoken()


def test_a_session_call_opens_on_the_goal_not_the_hello() -> None:
    spoken = _spoken()
    assert "Hi, it's Vox" not in spoken
    assert "fix the flaky importer test" in spoken
    assert spoken.endswith("What would you like to do?")


def test_an_open_decision_is_asked_before_anything_else() -> None:
    spoken = _spoken(
        pending_decision={
            "notification_type": "permission_prompt",
            "message": "Claude needs your permission to use Bash",
            "seq": 3,
        }
    )
    assert "I am waiting on you: Claude needs your permission to use Bash" in spoken
    assert "What would you like to do?" not in spoken


def test_an_open_failure_is_named_by_its_tool_and_not_its_message() -> None:
    spoken = _spoken(open_failure={"relay_seq": 1, "tool": "Bash", "result": "boom"})
    assert "A Bash step failed and is open." in spoken
    assert "boom" not in spoken


def test_a_long_goal_is_spoken_clipped_on_one_line() -> None:
    spoken = _spoken(goal="make the importer retry\n" + "words " * 100)
    assert "\n" not in spoken
    assert len(spoken) < 400
    assert "…" in spoken


def test_a_briefed_call_names_the_topic_and_is_no_greeting() -> None:
    spoken = _spoken(topic="the importer database.")
    assert spoken == "Picking this back up: I have the notes on the importer database."


def test_a_goalless_session_opens_on_what_is_open() -> None:
    spoken = _spoken(
        goal=None, open_failure={"relay_seq": 1, "tool": "Bash", "result": "x"}
    )
    assert spoken == (
        "Picking this back up. A Bash step failed and is open. "
        "What would you like to do?"
    )


def test_a_goalless_session_with_a_question_asks_it_and_keeps_its_question_mark() -> (
    None
):
    spoken = _spoken(
        goal=None,
        pending_decision={
            "notification_type": "idle_prompt",
            "message": "Which backoff?",
            "seq": 1,
        },
    )
    assert spoken == "Picking this back up. I am waiting on you: Which backoff?"


@pytest.mark.parametrize("unbroken", ["https://example.test/" + "a" * 300, "x" * 300])
def test_a_long_unbroken_goal_keeps_a_character_clipped_prefix(unbroken: str) -> None:
    spoken = _spoken(goal=unbroken)
    assert f"Picking this back up: {unbroken[:140]}…" in spoken


@pytest.mark.parametrize("unbroken", ["https://example.test/" + "a" * 300, "x" * 300])
def test_a_long_unbroken_question_keeps_a_character_clipped_prefix(
    unbroken: str,
) -> None:
    spoken = _spoken(
        pending_decision={
            "notification_type": "idle_prompt",
            "message": unbroken,
            "seq": 1,
        }
    )
    assert f"I am waiting on you: {unbroken[:160]}…" in spoken


@pytest.mark.parametrize("lead", ["fix ", "... "])
def test_an_early_space_never_reduces_a_long_goal_to_its_first_word(lead: str) -> None:
    goal = lead + "https://example.test/" + "a" * 300
    assert f"Picking this back up: {goal[:140]}…" in _spoken(goal=goal)


@pytest.mark.parametrize("lead", ["see ", "... "])
def test_an_early_space_never_reduces_a_long_question_to_its_first_word(
    lead: str,
) -> None:
    message = lead + "https://example.test/" + "a" * 300
    spoken = _spoken(
        pending_decision={
            "notification_type": "idle_prompt",
            "message": message,
            "seq": 1,
        }
    )
    assert f"I am waiting on you: {message[:160]}…" in spoken
