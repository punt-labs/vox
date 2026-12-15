"""Tests for ``VoiceCallFlags`` -- bare ``vox call`` flags into start options."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

import pytest
import typer

from punt_vox.commands.voice_call_flags import VoiceCallFlags
from punt_vox.option_file import OptionFile

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.commands.option_files import OptionFiles


@final
class _RecordingFiles:
    """Opens nothing; records which option files were asked for."""

    __slots__ = ("opened",)
    opened: list[tuple[Path, str]]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.opened = []
        return self

    def __call__(self, path: Path, option: str, /) -> _Text:
        self.opened.append((path, option))
        return _Text()


@final
class _Text:
    __slots__ = ()

    def text(self) -> str:
        return '{"pcm_path": "turn.pcm"}\n'


def test_the_production_opener_meets_the_contract() -> None:
    files: OptionFiles = OptionFile
    assert callable(files)


@pytest.mark.parametrize(
    ("headset", "aec", "fields"),
    [
        (False, False, {}),
        (True, False, {"echo_control": "headset"}),
        (False, True, {"echo_control": "aec"}),
    ],
)
def test_live_flags_serialize_the_echo_declaration(
    headset: bool, aec: bool, fields: dict[str, object]
) -> None:
    options = VoiceCallFlags(OptionFile).options(None, headset=headset, aec=aec)
    assert options.wire() == fields


def test_the_script_is_read_through_the_injected_opener(tmp_path: Path) -> None:
    files = _RecordingFiles()
    script = tmp_path / "call.jsonl"
    options = VoiceCallFlags(files).options(script, headset=False, aec=False)
    assert files.opened == [(script, "--script")]
    assert options.wire() == {"script": [{"pcm_path": str(tmp_path / "turn.pcm")}]}


def test_a_real_script_file_serializes_its_turns(tmp_path: Path) -> None:
    script = tmp_path / "call.jsonl"
    script.write_text('{"pcm_path": "turn.pcm", "pause_s": 0.5}\n', encoding="utf-8")
    options = VoiceCallFlags(OptionFile).options(script, headset=False, aec=False)
    assert options.wire() == {
        "script": [{"pcm_path": str(tmp_path / "turn.pcm"), "pause_s": 0.5}]
    }


def test_headset_and_aec_together_are_refused_before_any_file_is_read() -> None:
    files = _RecordingFiles()
    with pytest.raises(typer.BadParameter, match="mutually exclusive"):
        VoiceCallFlags(files).options(None, headset=True, aec=True)
    assert files.opened == []


def test_brief_and_no_brief_together_are_refused_before_any_file_is_read(
    tmp_path: Path,
) -> None:
    files = _RecordingFiles()
    with pytest.raises(typer.BadParameter, match="--brief and --no-brief"):
        VoiceCallFlags(files).options(
            None,
            headset=False,
            aec=False,
            brief=tmp_path / "brief.json",
            no_brief=True,
        )
    assert files.opened == []


def test_a_missing_script_is_a_usage_error_naming_the_option(tmp_path: Path) -> None:
    with pytest.raises(typer.BadParameter, match="--script"):
        VoiceCallFlags(OptionFile).options(
            tmp_path / "missing.jsonl", headset=False, aec=False
        )


def test_a_script_with_an_echo_flag_is_refused_before_the_script_is_read(
    tmp_path: Path,
) -> None:
    files = _RecordingFiles()
    with pytest.raises(typer.BadParameter, match="apply only to live calls"):
        VoiceCallFlags(files).options(tmp_path / "call.jsonl", headset=True, aec=False)
    assert files.opened == []
