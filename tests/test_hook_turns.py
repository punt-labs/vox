"""The conversation fold of one session: goal, last reply and recent exchanges."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from punt_vox.voxd.hook_exchanges import MESSAGE_CHARS, Exchange
from punt_vox.voxd.hook_turns import HookTurns

if TYPE_CHECKING:
    import pytest


def test_the_newest_prompt_is_the_goal_and_the_newest_reply_the_assistant() -> None:
    turns = HookTurns()
    turns.prompt(1, "first")
    turns.stop(2, "one")
    turns.prompt(3, "second")
    assert turns.goal == (3, "second")
    assert turns.assistant == (2, "one")


def test_an_older_prompt_never_replaces_a_newer_goal() -> None:
    turns = HookTurns()
    turns.prompt(5, "newer")
    turns.prompt(2, "older")
    assert turns.goal == (5, "newer")


def test_a_command_moves_the_cursor_but_is_neither_goal_nor_exchange() -> None:
    turns = HookTurns()
    turns.prompt(1, "fix it")
    turns.prompt(4, "/vox:call")
    assert (turns.goal, turns.prompt_seq) == ((1, "fix it"), 4)
    assert turns.exchanges() == (Exchange("fix it", ""),)


def test_restore_sets_the_durable_fields_and_leaves_the_exchanges_alone() -> None:
    turns = HookTurns()
    turns.prompt(1, "q")
    turns.restore((9, "answer"), (8, "goal"), 10)
    assert (turns.assistant, turns.goal, turns.prompt_seq) == (
        (9, "answer"),
        (8, "goal"),
        10,
    )
    assert turns.exchanges() == (Exchange("q", ""),)


def test_a_runaway_message_is_clipped_and_an_ordinary_one_is_kept_whole() -> None:
    turns = HookTurns()
    turns.prompt(1, "p" * 5_000)
    turns.stop(2, "r" * (MESSAGE_CHARS + 500))
    (kept,) = turns.exchanges()
    assert len(kept.prompt) == 5_000
    assert len(kept.reply) == MESSAGE_CHARS + len("...")


def test_a_commands_reply_leaves_the_reply_to_the_prompt_before_it() -> None:
    turns = HookTurns()
    turns.prompt(1, "fix the failing test")
    turns.stop(2, "Fixed the test")
    turns.prompt(3, "/vox:recap")
    turns.stop(4, "Recap: ...")
    assert turns.exchanges() == (Exchange("fix the failing test", "Fixed the test"),)


def test_a_clipped_message_is_flagged_and_the_clip_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    turns = HookTurns()
    with caplog.at_level(logging.INFO):
        turns.prompt(1, "p" * (MESSAGE_CHARS + 10))
        turns.stop(2, "r" * (MESSAGE_CHARS + 10))
        turns.prompt(3, "short")
        turns.stop(4, "also short")
    first, second = turns.exchanges()
    assert (first.prompt_clipped, first.reply_clipped) == (True, True)
    assert (second.prompt_clipped, second.reply_clipped) == (False, False)
    clips = [r.getMessage() for r in caplog.records if "clipped" in r.getMessage()]
    assert len(clips) == 2
    assert "p" * 20 not in caplog.text


def test_a_message_exactly_at_the_bound_is_not_clipped() -> None:
    turns = HookTurns()
    turns.prompt(1, "p" * MESSAGE_CHARS)
    (kept,) = turns.exchanges()
    assert kept.prompt_clipped is False
