"""Tests for punt_vox.plugins.claude_code.hook_session -- what a hook goes by."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.hook_envelope import HookEnvelope
from punt_vox.core.types.session_view import SessionView, ViewRequest
from punt_vox.plugins.claude_code.hook_session import HookSession

if TYPE_CHECKING:
    from pathlib import Path


def _session(client: MagicMock, cwd: Path, session: str = "s") -> HookSession:
    envelope = HookEnvelope.parse({"cwd": str(cwd), "session_id": session})
    return HookSession(lambda: client, envelope)


@pytest.mark.parametrize(("session", "asked"), [("s", "s"), ("", None)])
def test_it_asks_for_its_own_session(
    tmp_path: Path, session: str, asked: str | None
) -> None:
    client = MagicMock()
    client.session_view.return_value = SessionView(notify="c", repo_name="vox")
    assert _session(client, tmp_path, session).view() is not None
    client.session_view.assert_called_once_with(ViewRequest(str(tmp_path), asked))


def test_it_is_silent_where_vox_is_not_configured(tmp_path: Path) -> None:
    client = MagicMock()
    client.session_view.return_value = SessionView(configured=False)
    assert _session(client, tmp_path).view() is None


@pytest.mark.parametrize(
    "error", [VoxdConnectionError("refused"), VoxdProtocolError("bad reply")]
)
def test_it_is_silent_and_says_why_when_voxd_cannot_answer(
    tmp_path: Path, error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    client = MagicMock()
    client.session_view.side_effect = error
    with caplog.at_level(logging.WARNING):
        assert _session(client, tmp_path).view() is None
    assert f"staying silent: {error}" in caplog.text


def test_it_names_a_settings_file_that_was_passed_over(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    client = MagicMock()
    client.session_view.return_value = SessionView(unreadable="/r/vox.md")
    with caplog.at_level(logging.WARNING):
        assert _session(client, tmp_path).view() is not None
    assert "/r/vox.md" in caplog.text
