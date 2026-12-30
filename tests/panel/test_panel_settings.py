"""Unit tests for the panel's held settings."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from _settings_daemon import exchange_at, holding

from punt_vox.client.settings_delivery import SettingsDelivery
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.types.errors import ConfigValueError
from punt_vox.core.types.provider_names import PROVIDER_NAMES
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.panel.control_push import ControlPush
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.panel_selection import PanelSelection
from punt_vox.panel.panel_settings import PanelSettings
from punt_vox.panel.selection_pick import PickOutcome

if TYPE_CHECKING:
    from pathlib import Path


class TestPanelSettings:
    def test_an_old_resync_cannot_replace_newer_settings(self, tmp_path: Path) -> None:
        """DiscardPoll leaves the latest snapshot and notice untouched."""
        settings = PanelSettings(
            exchange_at(MagicMock(spec=VoxClientSync), "/work/repo")
        )
        before = settings.snapshot()
        current = before.with_provider("espeak", roster=("en",), model=None, voice="en")
        stale = before.with_provider(
            "elevenlabs", roster=("matilda",), model=None, voice="matilda"
        )
        assert settings.replace_if_current(before, current, PanelNotice.silent())
        assert not settings.replace_if_current(
            before, stale, None, refresh_notice=PanelNotice.voxd_unavailable()
        )
        assert settings.snapshot() is current
        assert settings.scene().notice == PanelNotice.silent()

    def test_a_commit_reaches_the_daemon_for_the_sessions_repo(
        self, tmp_path: Path
    ) -> None:
        client = MagicMock(spec=VoxClientSync)
        client.select_voice.return_value = VoiceSelection(
            VoiceTriple("openai", "tts-1", "alloy"), SelectionResult.ok, False, ""
        )
        client.voices.return_value = ["alloy"]
        settings = PanelSettings(
            exchange_at(MagicMock(spec=VoxClientSync), "/work/repo")
        )
        selection = PanelSelection(client, "/work/repo")

        assert (
            selection.provider(settings, PROVIDER_NAMES.index("openai") + 1)
            is ControlPush.REFRESH
        )

        client.select_voice.assert_called_once_with(
            SelectionRequest(provider="openai", repo="/work/repo")
        )
        assert settings.snapshot().voice == "alloy"

    def test_a_notify_click_during_a_pick_is_not_shown_stale(
        self, tmp_path: Path
    ) -> None:
        """The reply carries the notify the pick began with; the click came after."""
        client = MagicMock(spec=VoxClientSync)
        client.session_settings.return_value = SettingsReply(notify="c", speak="y")
        settings = PanelSettings(exchange_at(client, "/work/repo"))
        began_with = settings.snapshot()
        settings.commit_notify("c")
        reply = began_with.with_provider(
            "openai", roster=("alloy",), model="tts-1", voice="alloy"
        )

        settings.install_pick(PickOutcome(reply, PanelNotice.silent(), corrects=False))

        held = settings.snapshot()
        assert (held.notify, held.speak) == ("c", "y")
        assert held.provider == "openai"


class TestCommits:
    """A notify or speak change is the daemon's write; the panel adopts its reply."""

    @staticmethod
    def _settings(reply: SettingsReply | Exception) -> tuple[PanelSettings, MagicMock]:
        client = MagicMock(spec=VoxClientSync)
        if isinstance(reply, Exception):
            client.session_settings.side_effect = reply
        else:
            client.session_settings.return_value = reply
        return PanelSettings(exchange_at(client, "/work/repo")), client

    def test_a_speak_commit_asks_the_daemon_and_holds_the_mode(self) -> None:
        settings, client = self._settings(SettingsReply(speak="n"))

        assert settings.commit_speak("n") is ControlPush.REFRESH

        client.session_settings.assert_called_once_with(
            SettingsRequest(repo="/work/repo", speak="n")
        )
        assert settings.snapshot().speak == "n"

    def test_a_notify_commit_holds_the_speech_the_daemon_turned_on(self) -> None:
        settings, client = self._settings(SettingsReply(notify="y", speak="y"))

        settings.commit_notify("y")

        client.session_settings.assert_called_once_with(
            SettingsRequest(repo="/work/repo", notify="y")
        )
        held = settings.snapshot()
        assert (held.notify, held.speak) == ("y", "y")

    def test_a_notify_commit_leaves_speech_alone_when_the_daemon_did(self) -> None:
        settings, _ = self._settings(SettingsReply(notify="c"))
        before = settings.snapshot().speak

        settings.commit_notify("c")

        assert settings.snapshot().speak == before

    def test_a_refusal_raises_and_holds_nothing(self) -> None:
        settings, _ = self._settings(SettingsReply(error="/r/vox.md: no closing ---"))
        before = settings.snapshot()

        with pytest.raises(ConfigValueError, match="no closing"):
            settings.commit_notify("c")

        assert settings.snapshot() is before

    def test_a_refusal_raises_its_warning_too(self) -> None:
        reply = SettingsReply(error="no closing ---", warning="speak not applied")
        settings, _ = self._settings(reply)

        with pytest.raises(ConfigValueError) as refused:
            settings.commit_notify("c")
        assert str(refused.value) == "no closing --- (warning: speak not applied)"

    def test_an_unreachable_daemon_keeps_the_choice_for_retry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        held: list[SettingsRequest] = []
        monkeypatch.setattr(SettingsDelivery, "keep", holding(held))
        settings, _ = self._settings(VoxdConnectionError("voxd is not running"))

        settings.commit_speak("n")

        assert held == [SettingsRequest(repo="/work/repo", speak="n")]
        assert settings.snapshot().speak == "n"

    def test_a_choice_held_for_retry_is_not_shown_as_saved(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(SettingsDelivery, "keep", holding([]))
        settings, _ = self._settings(VoxdConnectionError("voxd is not running"))

        settings.commit_notify("c")

        notice = settings.scene().notice
        assert notice.is_present
        assert "retried" in notice.message
