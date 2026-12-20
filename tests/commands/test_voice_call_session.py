"""Tests for the session a call is placed from."""

from __future__ import annotations

import pytest

from punt_vox.cli.commands.voice_call_session import CallSession


def test_a_session_call_names_its_session() -> None:
    env = {"CLAUDE_CODE_SESSION_ID": " abc-123 "}
    assert CallSession.from_environment(env).wire() == {"session_id": "abc-123"}


@pytest.mark.parametrize("env", [{}, {"CLAUDE_CODE_SESSION_ID": "  "}])
def test_a_call_outside_a_session_names_none(env: dict[str, str]) -> None:
    assert CallSession.from_environment(env).wire() == {}


def test_the_process_environment_is_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "from-process")
    assert CallSession.from_environment().wire() == {"session_id": "from-process"}
