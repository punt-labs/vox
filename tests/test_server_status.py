"""Verify ``StatusTool`` answers ``mic:status`` when the daemon is absent or silent."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from _program_fakes import FakeProgramGateway
from _settings_daemon import InProcessSettingsDaemon

from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.caller_settings import CallerSettings
from punt_vox.mcp.current_caller import CurrentCaller
from punt_vox.mcp.status import StatusTool
from punt_vox.mcp.vibe_command import MusicPreference

if TYPE_CHECKING:
    from collections.abc import Callable


def _client_holding(held: VoiceTriple | None) -> VoxClientSync:
    """Return a daemon client holding *held* for every repo (None: nothing usable)."""
    client = MagicMock(spec=VoxClientSync)
    client.select_voice.return_value = (
        VoiceSelection.unreachable("no usable provider")
        if held is None
        else VoiceSelection(held, SelectionResult.ok, False, "")
    )
    client.session_view.side_effect = InProcessSettingsDaemon().session_view
    client.provider_status.side_effect = VoxdConnectionError("voxd is down")
    return client


def _unreachable_client() -> VoxClientSync:
    """Return a daemon client whose every call fails to connect."""
    client = MagicMock(spec=VoxClientSync)
    client.session_view.side_effect = VoxdConnectionError("voxd is down")
    client.select_voice.side_effect = VoxdConnectionError("voxd is down")
    client.provider_status.side_effect = VoxdConnectionError("voxd is down")
    return client


def _status(
    client: Callable[[], VoxClientSync] = _unreachable_client,
    caller: CurrentCaller | None = None,  # None: the call names no session.
) -> dict[str, object]:
    """Return the decoded ``mic:status`` reply given by the daemon *client* reaches."""
    pref = MusicPreference(VibeTraceLog.default())
    settings = CallerSettings(
        lambda request: client().session_view(request), caller or CurrentCaller()
    )
    tool = StatusTool(settings, FakeProgramGateway, client, lambda: pref)
    reply: dict[str, object] = json.loads(tool.status())
    return reply


def test_a_daemon_holding_nothing_reports_unconfigured() -> None:
    block = _status(lambda: _client_holding(None))["provider_status"]
    assert isinstance(block, dict)
    assert (block["ready"], block["reason"]) == (False, "unconfigured")


def test_unreachable_daemon_reports_voxd_unavailable() -> None:
    block = _status()["provider_status"]
    assert isinstance(block, dict)
    assert block["reason"] == "voxd_unavailable"


def test_unreachable_daemon_detail_carries_the_fault() -> None:
    block = _status()["provider_status"]
    assert isinstance(block, dict)
    assert block["detail"] == "voxd is down"


def test_the_reply_reports_the_daemons_choice_not_config() -> None:
    held = VoiceTriple("espeak", "", "en")

    reply = _status(lambda: _client_holding(held))

    assert (reply["provider"], reply["model"], reply["voice"]) == ("espeak", "", "en")


def test_without_voxd_the_settings_are_unknown_not_defaults() -> None:
    reply = _status()
    assert (reply["notify"], reply["speak"], reply["vibe_mode"]) == ("unknown",) * 3
    assert (reply["vibe"], reply["vibe_tags"]) == (None, None)


def test_a_call_that_names_no_session_is_answered_and_says_so() -> None:
    reply = _status(lambda: _client_holding(None))
    assert reply["vibe_mode"] == "auto"
    assert "vox plugin's hook" in str(reply["session_unidentified"])


def test_an_app_with_no_sessions_is_not_told_one_is_missing() -> None:
    caller = CurrentCaller()
    caller.serve(sessionless=True)
    assert "session_unidentified" not in _status(caller=caller)
