"""Verify ``StatusTool`` answers ``mic:status`` when the daemon is absent or silent."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from _program_fakes import FakeProgramGateway

import punt_vox.core.config
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.session_config import SessionConfig
from punt_vox.mcp.status import StatusTool
from punt_vox.mcp.vibe_command import MusicPreference

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.core.program_gateway import ProgramGateway


@pytest.fixture(autouse=True)
def _empty_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the session's refresh at an empty config dir, repository and global."""
    monkeypatch.setattr(punt_vox.core.config, "DEFAULT_CONFIG_DIR", tmp_path)
    monkeypatch.setattr("punt_vox.mcp.config_dir.ConfigDir.resolve", lambda: tmp_path)


def _client_holding(held: VoiceTriple | None) -> VoxClientSync:
    """Return a daemon client holding *held* for every repo (None: nothing usable)."""
    client = MagicMock(spec=VoxClientSync)
    client.select_voice.return_value = (
        VoiceSelection.unreachable("no usable provider")
        if held is None
        else VoiceSelection(held, SelectionResult.ok, False, "")
    )
    client.provider_status.side_effect = VoxdConnectionError("voxd is down")
    return client


def _unreachable_client() -> VoxClientSync:
    """Return a daemon client whose every call fails to connect."""
    client = MagicMock(spec=VoxClientSync)
    client.select_voice.side_effect = VoxdConnectionError("voxd is down")
    client.provider_status.side_effect = VoxdConnectionError("voxd is down")
    return client


def _tool(
    session: SessionConfig,
    program: ProgramGateway,
    client: Callable[[], VoxClientSync] = _unreachable_client,
) -> StatusTool:
    """Return a status tool over *session*, *program* and *client*."""
    pref = MusicPreference(VibeTraceLog.default())
    return StatusTool(lambda: session, lambda: program, client, lambda: pref)


def _status(
    session: SessionConfig,
    client: Callable[[], VoxClientSync] = _unreachable_client,
) -> dict[str, object]:
    """Return the decoded ``mic:status`` reply for *session*."""
    reply: dict[str, object] = json.loads(
        _tool(session, FakeProgramGateway(), client).status()
    )
    return reply


def test_a_daemon_holding_nothing_reports_unconfigured() -> None:
    block = _status(SessionConfig(), lambda: _client_holding(None))["provider_status"]
    assert isinstance(block, dict)
    assert (block["ready"], block["reason"]) == (False, "unconfigured")


def test_unreachable_daemon_reports_voxd_unavailable() -> None:
    block = _status(SessionConfig())["provider_status"]
    assert isinstance(block, dict)
    assert block["reason"] == "voxd_unavailable"


def test_unreachable_daemon_detail_carries_the_fault() -> None:
    block = _status(SessionConfig())["provider_status"]
    assert isinstance(block, dict)
    assert block["detail"] == "voxd is down"


def test_the_reply_reports_the_daemons_choice_not_config() -> None:
    held = VoiceTriple("espeak", "", "en")

    reply = _status(SessionConfig(), lambda: _client_holding(held))

    assert (reply["provider"], reply["model"], reply["voice"]) == ("espeak", "", "en")
