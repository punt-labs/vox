"""Tests for ``VibeTool`` -- the vibe tool's wiring to the real files."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from _program_fakes import FakeProgramGateway

from punt_vox.core.types.programs.control import CommandOutcome
from punt_vox.mcp.session_config import SessionConfig
from punt_vox.mcp.vibe import VibeTool

if TYPE_CHECKING:
    from pathlib import Path


def test_the_preference_traces_to_the_users_vibe_trace_file(
    hermetic_vibe_trace: Path,
) -> None:
    VibeTool.preference().confirm_stopped(CommandOutcome.ok(""))
    assert (hermetic_vibe_trace / "vibe-trace.log").read_text(
        encoding="utf-8"
    ).splitlines() == ["[vibe-trace] music off"]


def test_a_vibe_writes_the_config_and_traces_the_set(
    tmp_path: Path, hermetic_vibe_trace: Path
) -> None:
    pref = VibeTool.preference()
    tool = VibeTool(SessionConfig(), FakeProgramGateway(), lambda: tmp_path, pref)
    reply = json.loads(tool.apply("calm", None, None))
    assert reply["vibe"]["vibe"] == "calm"
    assert "calm" in (tmp_path / "vox.local.md").read_text(encoding="utf-8")
    (line,) = (
        (hermetic_vibe_trace / "vibe-trace.log")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert line.startswith("[vibe-trace] vibe set mood=calm ")
    assert line.endswith(" style=-")
