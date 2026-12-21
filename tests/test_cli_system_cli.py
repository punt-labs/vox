"""Tests for SystemCli: install, uninstall, doctor, mcp and the cache group."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import typer
from typer.testing import CliRunner

from punt_vox.cli.cli_output import CliOutput
from punt_vox.cli.installers import installer_registry
from punt_vox.cli.io import OutputFlags
from punt_vox.cli.system_cli import SystemCli
from punt_vox.core.output_formatter import OutputFormatter
from punt_vox.setup.doctor_result import CheckResult, CheckResults

_MODULE = "punt_vox.cli.system_cli"


def _output() -> CliOutput:
    formatter = OutputFormatter()
    return CliOutput(formatter, OutputFlags(formatter))


def _app() -> typer.Typer:
    app = typer.Typer()
    system = SystemCli(_output(), installer_registry())
    system.register_cache(app)
    system.register(app)
    return app


def test_commands_and_cache_group_register() -> None:
    app = _app()
    names = [command.name for command in app.registered_commands]
    assert names == ["doctor", "install", "uninstall", "mcp"]
    assert [group.name for group in app.registered_groups] == ["cache"]


def test_uninstall_without_claude_exits_one() -> None:
    with patch(f"{_MODULE}.shutil.which", return_value=None):
        result = CliRunner().invoke(_app(), ["uninstall"])

    assert result.exit_code == 1
    assert "claude CLI not found" in result.output


def test_uninstall_reports_a_failed_plugin_command() -> None:
    with (
        patch(f"{_MODULE}.shutil.which", return_value="/usr/bin/claude"),
        patch(f"{_MODULE}.subprocess.run") as run,
    ):
        run.return_value.returncode = 4
        result = CliRunner().invoke(_app(), ["uninstall"])

    assert result.exit_code == 1
    assert "exited 4" in result.output


@patch(f"{_MODULE}.VoxClientSync")
def test_cache_clear_reports_the_count(client_cls: MagicMock) -> None:
    client_cls.return_value.cache_clear.return_value = 3

    result = CliRunner().invoke(_app(), ["cache", "clear"])

    assert result.exit_code == 0, result.output
    assert "Cleared 3 cached files." in result.output


def test_doctor_reports_a_failed_check_then_exits_one() -> None:
    failed = CheckResults([CheckResult.fail("Daemon: not running")])
    with patch("punt_vox.setup.doctor.DoctorCheck.run_all", return_value=failed):
        result = CliRunner().invoke(_app(), ["doctor", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["failed"] == 1
    assert payload["checks"][0]["message"] == "Daemon: not running"
