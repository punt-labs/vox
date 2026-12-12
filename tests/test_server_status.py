"""Verify ``StatusTool`` answers ``mic:status`` when the daemon is absent or silent."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from _program_fakes import FakeProgramGateway

import punt_vox.server
from punt_vox.client_errors import VoxdConnectionError
from punt_vox.client_sync import VoxClientSync
from punt_vox.server import SessionConfig
from punt_vox.server_status import StatusTool
from punt_vox.vibe_command import MusicPreference

if TYPE_CHECKING:
    from punt_vox.program_gateway import ProgramGateway


@pytest.fixture(autouse=True)
def _no_repo_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the session's refresh from reading any repository's config."""
    monkeypatch.setattr(punt_vox.server, "_find_config_dir", lambda: None)


def _unreachable_client() -> VoxClientSync:
    """Return a daemon client whose every call fails to connect."""
    client = MagicMock(spec=VoxClientSync)
    client.provider_status.side_effect = VoxdConnectionError("voxd is down")
    return client


def _tool(session: SessionConfig, program: ProgramGateway) -> StatusTool:
    """Return a status tool over *session* and *program* with an absent daemon."""
    pref = MusicPreference()
    return StatusTool(
        lambda: session, lambda: program, _unreachable_client, lambda: pref
    )


def _status(session: SessionConfig) -> dict[str, object]:
    """Return the decoded ``mic:status`` reply for *session*."""
    reply: dict[str, object] = json.loads(_tool(session, FakeProgramGateway()).status())
    return reply


def test_no_declared_provider_reports_unconfigured() -> None:
    block = _status(SessionConfig())["provider_status"]
    assert isinstance(block, dict)
    assert (block["ready"], block["reason"]) == (False, "unconfigured")


def test_unreachable_daemon_reports_voxd_unavailable() -> None:
    block = _status(SessionConfig(_provider="espeak"))["provider_status"]
    assert isinstance(block, dict)
    assert (block["name"], block["reason"]) == ("espeak", "voxd_unavailable")


def test_unreachable_daemon_detail_carries_the_fault() -> None:
    block = _status(SessionConfig(_provider="espeak"))["provider_status"]
    assert isinstance(block, dict)
    assert block["detail"] == "voxd is down"


def test_reply_reads_the_session_at_call_time() -> None:
    session = SessionConfig()
    tool = _tool(session, FakeProgramGateway())
    session.set_notify("c")
    assert json.loads(tool.status())["notify"] == "c"
