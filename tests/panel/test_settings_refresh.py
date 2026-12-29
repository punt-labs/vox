"""Test the snapshot and notice policy used for write-failure recovery."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from _settings_daemon import exchange_at

from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.config import ConfigStore
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.panel.panel_notice import PanelNotice
from punt_vox.panel.panel_settings import PanelSettings
from punt_vox.panel.service import VoxPanelService
from punt_vox.panel.settings_refresh import RefreshNotices, SettingsRefresh

if TYPE_CHECKING:
    from pathlib import Path


def _held(provider: str, model: str, voice: str) -> VoiceSelection:
    return VoiceSelection(
        VoiceTriple(provider, model, voice), SelectionResult.ok, False, ""
    )


def test_reload_while_offline_keeps_disk_modes_current(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    store.write_fields({"notify": "c", "speak": "n"})
    client = MagicMock(spec=VoxClientSync)
    client.select_voice.side_effect = VoxdConnectionError("offline")
    service = VoxPanelService(client, ConfigStore(tmp_path))
    service.prefetch()
    scene = service.scene()
    assert (scene.state.notify, scene.state.speak) == ("c", "n")
    assert scene.notice == PanelNotice.voxd_unavailable()
    store.write_fields({"notify": "n", "speak": "y"})
    assert service.refresh(external=True)
    scene = service.scene()
    assert (scene.state.notify, scene.state.speak) == ("n", "y")
    assert scene.notice == PanelNotice.voxd_unavailable()
    client.synthesize.assert_not_called()


@pytest.mark.parametrize("unavailable", [False, True], ids=["reread", "retain"])
def test_recovering_a_write_failure_rereads_the_daemons_choice(
    tmp_path: Path, unavailable: bool
) -> None:
    """The held snapshot changes only on a usable read of what the daemon holds."""
    store = ConfigStore(tmp_path)
    client = MagicMock(spec=VoxClientSync)
    client.select_voice.return_value = _held("openai", "tts-1", "alloy")
    client.voices.return_value = ["alloy"]
    settings = PanelSettings(exchange_at(client, "/work/repo"))
    refresh = SettingsRefresh(client, store, None)
    assert refresh.refresh(settings)
    before = settings.snapshot()

    if unavailable:
        client.select_voice.side_effect = VoxdConnectionError("daemon unavailable")
    else:
        client.select_voice.return_value = _held("espeak", "", "af")
        client.voices.return_value = ["af"]

    assert refresh.refresh(settings, RefreshNotices.write_failure("voice", "disk full"))
    scene = settings.scene()
    if unavailable:
        assert settings.snapshot() is before
        assert scene.notice == PanelNotice.write_failed_and_voxd_unavailable(
            "voice", "disk full"
        )
    else:
        assert (scene.state.provider, scene.state.voice, scene.state.roster) == (
            "espeak",
            "af",
            ("af",),
        )
        assert scene.notice == PanelNotice.write_failed("voice", "disk full")
