"""Tests for SettingsCli: vibe, model, provider, voice, version and status."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import typer
from _config_resolvers import resolver_at
from typer.testing import CliRunner

from punt_vox import __version__
from punt_vox.cli.cli_output import CliOutput
from punt_vox.cli.io import OutputFlags
from punt_vox.cli.settings_cli import SettingsCli
from punt_vox.core.output_formatter import OutputFormatter

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _output() -> CliOutput:
    formatter = OutputFormatter()
    return CliOutput(formatter, OutputFlags(formatter))


def _app() -> typer.Typer:
    app = typer.Typer()
    settings = SettingsCli(_output())
    settings.register_vibe(app)
    settings.register(app)
    return app


def test_commands_register_in_help_order() -> None:
    names = [command.name for command in _app().registered_commands]
    assert names == ["vibe", "model", "provider", "voice", "version", "status"]


def test_version_takes_json_after_its_name() -> None:
    result = CliRunner().invoke(_app(), ["version", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"version": __version__}


def test_vibe_takes_json_after_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
    monkeypatch.setattr("punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path))

    result = CliRunner().invoke(_app(), ["vibe", "excited", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"vibe": "excited", "vibe_mode": "manual"}


def test_vibe_rejects_an_empty_cue_as_a_bad_mood(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
    monkeypatch.setattr("punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path))

    result = CliRunner().invoke(_app(), ["vibe", " "])

    assert result.exit_code == 2
    assert "mood" in result.output.lower()
