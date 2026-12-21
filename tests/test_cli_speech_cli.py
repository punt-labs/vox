"""Tests for SpeechCli: ``vox say`` and ``vox log`` on an app of their own."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import typer
from typer.testing import CliRunner

from punt_vox.cli.cli_output import CliOutput
from punt_vox.cli.io import OutputFlags
from punt_vox.cli.speech_cli import SpeechCli
from punt_vox.client.results import SynthesizeResult
from punt_vox.core.output_formatter import OutputFormatter

_CLIENT = "punt_vox.cli.speech_cli.VoxClientSync"


def _output() -> CliOutput:
    formatter = OutputFormatter()
    return CliOutput(formatter, OutputFlags(formatter))


def _app() -> typer.Typer:
    app = typer.Typer()
    speech = SpeechCli(_output())
    speech.register_say(app)
    speech.register_log(app)
    return app


def test_both_commands_register_under_their_names() -> None:
    names = [command.name for command in _app().registered_commands]
    assert names == ["say", "log"]


@patch(_CLIENT)
def test_log_takes_json_after_its_name(client_cls: MagicMock) -> None:
    client_cls.return_value.set_log_level.return_value = "debug"

    result = CliRunner().invoke(_app(), ["log", "debug", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"log_level": "debug"}


@patch(_CLIENT)
def test_say_sends_each_text_to_voxd(client_cls: MagicMock) -> None:
    client_cls.return_value.synthesize.return_value = SynthesizeResult(request_id="r1")

    result = CliRunner().invoke(_app(), ["say", "hello"])

    assert result.exit_code == 0, result.output
    assert client_cls.return_value.synthesize.call_args.args[0] == "hello"
