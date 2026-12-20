"""Tests for the voice call start fields."""

from pathlib import Path

import pytest
import typer

from punt_vox.cli.commands.voice_call_options import VoiceCallOptions
from punt_vox.cli.commands.voice_call_script import ScriptTurn, VoiceCallScript


def test_options_cannot_combine_script_and_echo_control() -> None:
    with pytest.raises(typer.BadParameter, match="apply only to live calls"):
        VoiceCallOptions(VoiceCallScript(()), "headset")


@pytest.mark.parametrize("echo", ["headset", "aec"])
def test_live_options_serialize_echo_declaration(echo: str) -> None:
    options = VoiceCallOptions(None, "headset" if echo == "headset" else "aec")
    assert options.wire() == {"echo_control": echo}


def test_script_options_serialize_the_read_turns(tmp_path: Path) -> None:
    turn: ScriptTurn = {"pcm_path": str(tmp_path / "turn.pcm"), "pause_s": 0.5}
    script = VoiceCallScript((turn,))
    assert VoiceCallOptions(script, None).wire() == {"script": [turn]}


def test_a_limit_of_no_time_is_refused() -> None:
    with pytest.raises(typer.BadParameter, match="above 0 seconds"):
        VoiceCallOptions(None, None).limited(0)
