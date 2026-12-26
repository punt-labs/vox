"""Tests for call_input -- the caller audio one call_start request asks for."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.voice_call.call_audio import call_input
from punt_vox.daemon.voice_call.inputs import ScriptInput

if TYPE_CHECKING:
    from pathlib import Path


async def test_a_script_request_reads_its_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOX_PCM_OUTPUT", "silent")
    pcm = tmp_path / "turn.pcm"
    pcm.write_bytes(b"\x02" * 64)
    msg: dict[str, object] = {"type": "call_start", "script": [{"pcm_path": str(pcm)}]}

    assert isinstance(await call_input(msg), ScriptInput)


async def test_an_unknown_output_switch_refuses_before_reading_the_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOX_PCM_OUTPUT", "speakers")
    missing = tmp_path / "never-read.pcm"
    msg: dict[str, object] = {
        "type": "call_start",
        "script": [{"pcm_path": str(missing)}],
    }

    with pytest.raises(ValueError, match="VOX_PCM_OUTPUT"):
        await call_input(msg)
