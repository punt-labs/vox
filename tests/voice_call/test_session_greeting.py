"""Tests for the spoken opener of a session call."""

from __future__ import annotations

import pytest

from punt_vox.daemon.voice_call.session_block import SessionBlock
from punt_vox.daemon.voice_call.session_greeting import SessionGreeting

from .fakes import snapshot

_FAILURE = {"relay_seq": 1, "tool": "Bash", "result": "boom"}


def _question(message: str) -> dict[str, object]:
    return {"notification_type": "idle_prompt", "message": message, "seq": 1}


def _spoken(topic: str | None = None, **fields: object) -> str:
    block = SessionBlock.from_snapshot(snapshot(**fields))
    assert block is not None
    return SessionGreeting(block, topic=topic).spoken()


def test_the_opener_says_where_the_work_stands_from_the_last_reply() -> None:
    spoken = _spoken(last_assistant_message="Fixed the retry. The tests pass now.")
    assert spoken == (
        "Picking this back up. Where we left off: Fixed the retry. "
        "What would you like to do?"
    )


def test_the_opener_never_reads_the_last_prompt_back() -> None:
    goal = "Summarize what we are working on first."
    spoken = _spoken(goal=goal, last_assistant_message="Fixed the retry.")
    assert "Summarize" not in spoken
    assert "working on" not in spoken


def test_without_a_reply_the_opener_is_plain_even_with_a_goal() -> None:
    spoken = _spoken(goal="Summarize what we are working on first.")
    assert spoken == "Picking this back up. What would you like to do?"


def test_a_long_reply_is_clipped_on_a_word_boundary_in_one_line() -> None:
    spoken = _spoken(last_assistant_message="word " * 100 + "\nmore")
    assert "\n" not in spoken
    assert spoken.count("…") == 1
    where = spoken.split("Where we left off: ")[1].split(" What would")[0]
    assert len(where) <= 141
    assert where.rstrip("…").endswith("word")


@pytest.mark.parametrize("unbroken", ["https://example.test/" + "a" * 300, "x" * 300])
def test_a_long_unbroken_reply_keeps_a_character_clipped_prefix(unbroken: str) -> None:
    spoken = _spoken(last_assistant_message=unbroken)
    assert f"Where we left off: {unbroken[:140]}…" in spoken


@pytest.mark.parametrize("lead", ["see ", "... "])
def test_an_early_space_never_reduces_a_long_reply_to_its_first_word(lead: str) -> None:
    reply = lead + "https://example.test/" + "a" * 300
    assert f"Where we left off: {reply[:140]}…" in _spoken(last_assistant_message=reply)


def test_an_open_decision_is_asked_after_where_the_work_stands() -> None:
    spoken = _spoken(
        last_assistant_message="Changed the retry.",
        pending_decision=_question("Claude needs your permission to use Bash"),
    )
    assert spoken == (
        "Picking this back up. Where we left off: Changed the retry. "
        "I am waiting on you: Claude needs your permission to use Bash."
    )


def test_an_open_failure_is_named_by_its_tool_and_not_its_message() -> None:
    spoken = _spoken(open_failure=_FAILURE)
    assert "A Bash step failed and is open." in spoken
    assert "boom" not in spoken


@pytest.mark.parametrize("unbroken", ["https://example.test/" + "a" * 300, "x" * 300])
def test_a_long_unbroken_question_keeps_a_character_clipped_prefix(
    unbroken: str,
) -> None:
    spoken = _spoken(pending_decision=_question(unbroken))
    assert f"I am waiting on you: {unbroken[:160]}…" in spoken


def test_a_question_keeps_its_question_mark() -> None:
    spoken = _spoken(goal=None, pending_decision=_question("Which backoff?"))
    assert spoken == "Picking this back up. I am waiting on you: Which backoff?"


def test_a_goalless_session_with_a_reply_and_a_failure_says_both() -> None:
    spoken = _spoken(
        goal=None, last_assistant_message="Ran the suite.", open_failure=_FAILURE
    )
    assert spoken == (
        "Picking this back up. Where we left off: Ran the suite. "
        "A Bash step failed and is open. What would you like to do?"
    )


def test_a_briefed_call_names_the_topic_and_is_no_greeting() -> None:
    spoken = _spoken(topic="the importer database.")
    assert spoken == "Picking this back up: I have the notes on the importer database."
