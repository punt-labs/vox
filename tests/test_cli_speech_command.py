"""Tests for the speech commands that carry voice settings and API-key sources."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import typer
from _cli_text import plain
from typer.testing import CliRunner

from punt_vox.cli.api_key_resolver import ApiKeyResolver
from punt_vox.cli.io import OutputFlags
from punt_vox.cli.output_command import OutputCommand
from punt_vox.cli.speech_command import KeyedSpeechCommand, SpeechCommand
from punt_vox.core.output_formatter import OutputFormatter
from punt_vox.core.types.cli_synthesis import VoiceSettings
from punt_vox.core.types.voice_tuning import VoiceTuning

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()


def _app(cls: type[OutputCommand], seen: list[typer.Context]) -> typer.Typer:
    app = typer.Typer()
    flags = OutputFlags(OutputFormatter())

    def speak(ctx: typer.Context, text: str) -> None:
        seen.append(ctx)

    app.command("speak", cls=cls, context_settings=cls.context(flags))(speak)
    app.command("other")(lambda: None)
    return app


def test_the_verb_reads_its_voice_settings_as_one_value() -> None:
    seen: list[typer.Context] = []
    args = ["speak", "hi", "--voice", "@sarah", "--rate", "120"]
    result = runner.invoke(_app(SpeechCommand, seen), [*args, "--speaker-boost"])
    assert result.exit_code == 0, result.output
    assert SpeechCommand.settings(seen[0]) == VoiceSettings(
        voice="@sarah",
        language=None,
        rate=120,
        provider=None,
        model=None,
        tuning=VoiceTuning(
            stability=None,
            similarity=None,
            style=None,
            speaker_boost=True,
        ),
    )
    assert "voice" not in seen[0].params


def test_a_plain_speech_verb_takes_no_api_key() -> None:
    result = runner.invoke(_app(SpeechCommand, []), ["speak", "hi", "--api-key", "x"])
    assert result.exit_code == 2
    assert "--api-key" in plain(result.output)


def test_help_lists_voice_then_key_then_output_options() -> None:
    result = runner.invoke(
        _app(KeyedSpeechCommand, []), ["speak", "--help"], terminal_width=200
    )
    assert result.exit_code == 0, result.output
    order = ["--voice", "--speaker-boost", "--api-key-stdin", "--json", "--help"]
    text = plain(result.output)
    positions = [text.index(flag) for flag in order]
    assert positions == sorted(positions)


def test_a_keyed_verb_builds_a_resolver_from_the_chosen_source(tmp_path: Path) -> None:
    key_file = tmp_path / "key"
    key_file.write_text("sk_from_file\n", encoding="utf-8")
    key_file.chmod(0o600)
    seen: list[typer.Context] = []
    args = ["speak", "hi", "--api-key-file", str(key_file)]
    result = runner.invoke(_app(KeyedSpeechCommand, seen), args, env={})
    assert result.exit_code == 0, result.output
    resolver = KeyedSpeechCommand.key_resolver(seen[0])
    assert isinstance(resolver, ApiKeyResolver)
    assert resolver.resolve() == "sk_from_file"


def test_reading_settings_outside_a_speech_command_names_the_mistake() -> None:
    ctx = typer.Context(typer.main.get_command(_app(OutputCommand, [])))
    with pytest.raises(TypeError, match="voice settings"):
        SpeechCommand.settings(ctx)
    with pytest.raises(TypeError, match="API key"):
        KeyedSpeechCommand.key_resolver(ctx)
