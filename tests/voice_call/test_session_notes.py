"""What the session block withholds before anything reaches the call's model."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, cast

from punt_vox.daemon.hook_exchanges import Exchange
from punt_vox.daemon.voice_call.session_block import SessionBlock
from punt_vox.daemon.voice_call.session_greeting import SessionGreeting

from .fakes import snapshot

if TYPE_CHECKING:
    import pytest

    from punt_vox.daemon.voice_call.session_block import SessionBlock as Block

_KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2"
_KIND = "an API key"


def _block(exchanges: tuple[Exchange, ...] = (), **fields: object) -> SessionBlock:
    block = SessionBlock.from_snapshot(snapshot(**fields), exchanges)
    assert block is not None
    return block


def _notes(block: Block) -> dict[str, object]:
    wire: dict[str, object] = json.loads(block.render().splitlines()[-1])
    return wire


def _turns(block: Block) -> list[dict[str, str]]:
    return cast("list[dict[str, str]]", _notes(block)["recent_conversation"])


def test_an_earlier_prompt_holding_a_credential_is_withheld_but_keeps_its_slot() -> (
    None
):
    block = _block(
        (
            Exchange("first", "one", 1),
            Exchange(f"use {_KEY}", "ok", 3),
            Exchange("third", "3", 5),
            Exchange("now", "then", 7),
        )
    )
    assert [t["user"] for t in _turns(block)] == ["third", "[withheld]", "first"]
    assert _turns(block)[1]["assistant"] == "ok"
    assert _KEY not in block.render()


def test_an_earlier_reply_holding_a_credential_is_withheld_but_keeps_its_slot() -> None:
    block = _block(
        (Exchange("show me", f"the key is {_KEY}", 1), Exchange("x", "y", 3))
    )
    assert _turns(block) == [{"user": "show me", "assistant": "[withheld]"}]
    assert _KEY not in block.render()


def test_the_block_says_which_note_held_something_back_and_the_kind() -> None:
    block = _block((Exchange(f"use {_KEY}", "ok", 1), Exchange("x", "y", 3)))
    assert _notes(block)["withheld"] == {"recent_conversation": _KIND}


def test_the_newest_prompt_holding_a_credential_is_a_withheld_focus() -> None:
    block = _block((Exchange(f"use {_KEY}", "ok", 1),))
    assert _notes(block)["current_focus"] == "[withheld]"
    assert _notes(block)["withheld"] == {"current_focus": _KIND}
    assert _KEY not in block.render()


def test_a_withheld_focus_or_reply_is_never_spoken_by_the_opener() -> None:
    block = _block((Exchange(f"use {_KEY}", f"here {_KEY}", 1),))
    assert (block.focus, block.reply) == ("", "")
    spoken = SessionGreeting(block).spoken()
    assert "withheld" not in spoken
    assert _KEY not in spoken


def test_the_newest_reply_holding_a_credential_is_a_withheld_reply() -> None:
    block = _block((Exchange("show me", f"the key is {_KEY}", 1),))
    assert _notes(block)["last_assistant_message"] == "[withheld]"
    assert _notes(block)["withheld"] == {"last_assistant_message": _KIND}
    assert _KEY not in block.render()


def test_the_last_reply_is_screened_too() -> None:
    block = _block(last_assistant_message=f"here: {_KEY}")
    assert _notes(block)["last_assistant_message"] == "[withheld]"
    assert _notes(block)["withheld"] == {"last_assistant_message": _KIND}
    assert _KEY not in block.render()


def test_a_withheld_text_is_logged_by_kind_never_by_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        _block((Exchange(f"use {_KEY}", f"also {_KEY}", 1), Exchange("x", "y", 3)))
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings
    assert all(_KIND in w for w in warnings)
    assert _KEY not in caplog.text


def test_an_ordinary_exchange_passes_unchanged_and_nothing_is_marked() -> None:
    block = _block(
        (Exchange("fix the importer", "Changed the retry.", 1), Exchange("x", "y", 3))
    )
    assert _turns(block) == [
        {"user": "fix the importer", "assistant": "Changed the retry."}
    ]
    assert "withheld" not in _notes(block)


def test_a_git_sha_in_an_exchange_is_not_taken_for_a_secret() -> None:
    sha = "4f2a9c1e7b3d5a8f0c6e2b9d1a7f4c3e8b5d0a92"
    block = _block(
        (Exchange(f"what is {sha}?", f"commit {sha}", 1), Exchange("x", "y", 3))
    )
    assert _turns(block) == [{"user": f"what is {sha}?", "assistant": f"commit {sha}"}]


def test_a_goal_holding_a_credential_is_withheld_and_never_spoken() -> None:
    block = _block(goal=f"deploy with {_KEY}", last_assistant_message="ok")
    assert block.focus == ""
    spoken = SessionGreeting(block).spoken()
    assert _KEY not in spoken
    assert "withheld" not in spoken
    assert _notes(block)["current_focus"] == "[withheld]"
    assert _notes(block)["withheld"] == {"current_focus": _KIND}


def test_a_question_holding_a_credential_is_withheld_and_never_spoken() -> None:
    block = _block(
        pending_decision={
            "notification_type": "idle_prompt",
            "message": f"paste {_KEY}?",
            "seq": 1,
        }
    )
    assert block.decision == ""
    assert _KEY not in SessionGreeting(block).spoken()


def test_a_withheld_exchange_never_reaches_the_opener() -> None:
    block = _block((Exchange(f"use {_KEY}", f"ok {_KEY}"),))
    spoken = SessionGreeting(block).spoken()
    assert _KEY not in spoken
    assert "withheld" not in spoken
