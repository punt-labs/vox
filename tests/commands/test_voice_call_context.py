"""Tests for the line that says what context the call was given."""

from __future__ import annotations

from punt_vox.cli.commands.voice_call_context import ContextNotice


def test_a_session_call_says_this_session() -> None:
    assert ContextNotice("session").line() == "context: this session"


def test_a_mode_this_client_does_not_know_is_reported_as_voxd_said_it() -> None:
    assert ContextNotice("fresh:new-reason").line() == (
        "context: none (voxd reported fresh:new-reason)"
    )
