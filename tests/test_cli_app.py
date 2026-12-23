"""Tests for VoxApp, the root vox app the script and ``python -m`` both run."""

from __future__ import annotations

import json

from typer.testing import CliRunner

from punt_vox import __main__ as entry, __version__
from punt_vox.cli.app import VoxApp, app


def test_the_entry_module_runs_the_cli_app() -> None:
    assert entry.app is app


def test_global_json_flag_applies_to_the_command_after_it() -> None:
    result = CliRunner().invoke(VoxApp().typer, ["--json", "version"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"version": __version__}


def test_global_flags_reset_between_runs() -> None:
    root = VoxApp().typer
    runner = CliRunner()
    runner.invoke(root, ["--json", "version"])

    result = runner.invoke(root, ["version"])

    assert result.stdout == f"vox {__version__}\n"
