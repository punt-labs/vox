"""Verify ``StatusTool`` answers ``mic:status`` when the daemon is absent or silent."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from _program_fakes import FakeProgramGateway

import punt_vox.core.config
import punt_vox.server
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.server_status import StatusTool
from punt_vox.session_config import SessionConfig
from punt_vox.vibe_command import MusicPreference

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.program_gateway import ProgramGateway


@pytest.fixture(autouse=True)
def _empty_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the session's refresh at an empty config dir, repository and global."""
    monkeypatch.setattr(punt_vox.core.config, "DEFAULT_CONFIG_DIR", tmp_path)
    monkeypatch.setattr("punt_vox.config_dir.ConfigDir.resolve", lambda: tmp_path)


def _unreachable_client() -> VoxClientSync:
    """Return a daemon client whose every call fails to connect."""
    client = MagicMock(spec=VoxClientSync)
    client.provider_status.side_effect = VoxdConnectionError("voxd is down")
    return client


def _tool(session: SessionConfig, program: ProgramGateway) -> StatusTool:
    """Return a status tool over *session* and *program* with an absent daemon."""
    pref = MusicPreference(VibeTraceLog.default())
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
    sessions = [SessionConfig()]
    pref = MusicPreference(VibeTraceLog.default())
    tool = StatusTool(
        lambda: sessions[-1],
        FakeProgramGateway,
        _unreachable_client,
        lambda: pref,
    )
    sessions.append(SessionConfig(_provider="espeak"))
    assert json.loads(tool.status())["provider"] == "espeak"
