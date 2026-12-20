"""Tests for the vibe ports: the production adapters meet them and behave."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from punt_vox.core.config import ConfigStore
from punt_vox.core.config_writer import ConfigWriter
from punt_vox.core.vibe_trace import VibeTraceLog

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.mcp.vibe_ports import TraceLog, VibeConfig, VibeWrite


def test_the_trace_log_appends_one_line_per_event(tmp_path: Path) -> None:
    path = tmp_path / "vibe-trace.log"
    trace: TraceLog = VibeTraceLog(path)
    trace.record("vibe set mood=calm")
    trace.record("vibe set mood=bright")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0].endswith("vibe set mood=calm")
    assert lines[1].endswith("vibe set mood=bright")


def test_a_landed_config_write_replies_with_the_payload(tmp_path: Path) -> None:
    config: VibeConfig = ConfigWriter(lambda: tmp_path)
    written: VibeWrite = config.write_fields({"vibe": "calm"})
    assert written.error is None
    assert json.loads(written.reply({"vibe": "calm"})) == {"vibe": "calm"}
    assert ConfigStore(tmp_path).read_field("vibe") == "calm"
