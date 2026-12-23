"""Unit tests for the panel's held settings."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from punt_vox.client.sync import VoxClientSync
from punt_vox.core.config import ConfigStore
from punt_vox.core.types.provider_names import PROVIDER_NAMES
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
        settings = PanelSettings(ConfigStore(tmp_path))
        before = settings.snapshot()
        current = before.with_provider("espeak", roster=("en",), model=None, voice="en")
        stale = before.with_provider(
            "elevenlabs", roster=("matilda",), model=None, voice="matilda"
        )
        assert settings.replace_if_current(before, current, PanelNotice.silent())
        assert not settings.replace_if_current(
            before, stale, PanelNotice.voxd_unavailable(), refresh_notice=True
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
        settings = PanelSettings(ConfigStore(tmp_path))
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
        settings = PanelSettings(ConfigStore(tmp_path))
        began_with = settings.snapshot()
        settings.commit_notify("c")
        reply = began_with.with_provider(
            "openai", roster=("alloy",), model="tts-1", voice="alloy"
        )

        settings.install_pick(PickOutcome(reply, PanelNotice.silent(), corrects=False))

        held = settings.snapshot()
        assert (held.notify, held.speak) == ("c", "y")
        assert held.provider == "openai"
