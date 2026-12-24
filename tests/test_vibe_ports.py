"""Tests for the vibe ports: the production adapters meet them and behave."""

from __future__ import annotations

from typing import TYPE_CHECKING

from _settings_daemon import InProcessSettingsDaemon

from punt_vox.client.settings_exchange import SettingsExchange
from punt_vox.core.config import ConfigStore
from punt_vox.core.vibe import VibeChange
from punt_vox.core.vibe_trace import VibeTraceLog

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.mcp.vibe_ports import TraceLog, VibeSender


def test_the_trace_log_appends_one_line_per_event(tmp_path: Path) -> None:
    path = tmp_path / "vibe-trace.log"
    trace: TraceLog = VibeTraceLog(path)
    trace.record("vibe set mood=calm")
    trace.record("vibe set mood=bright")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0].endswith("vibe set mood=calm")
    assert lines[1].endswith("vibe set mood=bright")


def test_the_settings_exchange_lands_a_vibe_change(hermetic_config: Path) -> None:
    sender: VibeSender = SettingsExchange.over(InProcessSettingsDaemon, lambda: None)
    reply = sender.send_vibe(VibeChange(mood="calm"))
    assert reply.written() == {"vibe": "calm", "vibe_tags": ""}
    assert ConfigStore(hermetic_config).read_field("vibe") == "calm"
