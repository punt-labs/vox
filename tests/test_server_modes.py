"""Tests for punt_vox.mcp.modes -- the ``mic:notify`` and ``mic:speak`` tools.

Both are thin clients of the daemon's ``session_settings`` RPC: they send one
setting and show what the daemon wrote. The daemon's own rules are tested with
``SessionSettings`` in ``test_session_settings.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast, final

import pytest
from _settings_daemon import holding, repo_root_at

from punt_vox.client.settings_delivery import SettingsDelivery
from punt_vox.client.sync_protocol import SyncClient
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
from punt_vox.mcp.modes import ModeTools
from punt_vox.mcp.session_config import SessionConfig

_ROOT = Path("/work/repo")


@final
class _Daemon:
    """A daemon that answers each settings request with a fixed reply."""

    def __init__(self, reply: SettingsReply | Exception) -> None:
        self.reply = reply
        self.requests: list[SettingsRequest] = []

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@final
class _Session(SessionConfig):
    """A session that counts how often it re-reads the settings."""

    refreshed: int = 0

    def refresh_from_config(self, *, strict: bool = False) -> str | None:
        self.refreshed += 1
        return None


def _tools(daemon: _Daemon, session: SessionConfig | None = None) -> ModeTools:
    held = session or SessionConfig()

    def reread() -> None:
        held.refresh_from_config()

    return ModeTools(lambda: cast("SyncClient", daemon), reread)


@pytest.fixture(autouse=True)
def _repo_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the cwd's repo the fixed root every request is expected to carry."""
    monkeypatch.setattr("punt_vox.core.dirs.find_repo_root", repo_root_at(_ROOT))


def test_notify_sends_the_level_with_the_repo_root() -> None:
    daemon = _Daemon(SettingsReply(notify="c", speak="y"))
    reply = json.loads(_tools(daemon).notify("c"))
    assert daemon.requests == [SettingsRequest(repo=str(_ROOT), notify="c")]
    assert reply == {"notify": {"notify": "c", "speak": "y"}}


def test_notify_that_leaves_speech_alone_reports_only_the_level() -> None:
    reply = json.loads(_tools(_Daemon(SettingsReply(notify="y"))).notify("y"))
    assert reply == {"notify": {"notify": "y"}}


def test_speak_sends_the_mode_with_the_repo_root() -> None:
    daemon = _Daemon(SettingsReply(speak="y"))
    reply = json.loads(_tools(daemon).speak("y"))
    assert daemon.requests == [SettingsRequest(repo=str(_ROOT), speak="y")]
    assert reply == {"speak": "y"}


def test_speak_rejects_an_unknown_mode_without_asking_the_daemon() -> None:
    daemon = _Daemon(SettingsReply(speak="y"))
    reply = json.loads(_tools(daemon).speak("loud"))
    assert reply == {"error": "Invalid mode 'loud'. Use y/n."}
    assert daemon.requests == []


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_the_session_re_reads_the_settings_after_a_write(tool: str) -> None:
    session = _Session()
    tools = _tools(_Daemon(SettingsReply(notify="y", speak="y")), session)
    tools.notify("y") if tool == "notify" else tools.speak("y")
    assert session.refreshed == 1


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_a_refusal_is_an_error_envelope_and_the_session_is_left_alone(
    tool: str,
) -> None:
    session = _Session()
    tools = _tools(_Daemon(SettingsReply(error="/r/vox.md: no closing ---")), session)
    reply = json.loads(tools.notify("c") if tool == "notify" else tools.speak("y"))
    assert reply == {"error": "/r/vox.md: no closing ---"}
    assert session.refreshed == 0


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_a_notice_rides_the_reply_whether_or_not_the_write_landed(tool: str) -> None:
    notice = "vox.local.md left trackable: git said why"
    landed = _Daemon(SettingsReply(notify="y", speak="y", warning=notice))
    refused = _Daemon(SettingsReply(error="refused", warning=notice))
    for daemon in (landed, refused):
        tools = _tools(daemon)
        reply = json.loads(tools.notify("y") if tool == "notify" else tools.speak("y"))
        assert reply["warning"] == notice
    assert "error" not in json.loads(_tools(landed).speak("y"))


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_an_unreachable_daemon_keeps_the_change_and_says_so(
    tool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[SettingsRequest] = []
    monkeypatch.setattr(SettingsDelivery, "keep", holding(held))
    daemon = _Daemon(VoxdConnectionError("voxd is not running"))
    tools = _tools(daemon)
    reply = json.loads(tools.notify("y") if tool == "notify" else tools.speak("y"))
    assert "error" not in reply
    assert "kept and retried" in reply["warning"]
    assert len(held) == 1
    assert held[0] == daemon.requests[0]
