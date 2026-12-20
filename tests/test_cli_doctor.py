"""Tests for the doctor CLI's rendering and exit status."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
import typer
from _installers import INSTALLERS

from punt_vox.cli.doctor import DoctorCli
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.output_formatter import OutputFormatter
from punt_vox.setup.doctor_result import CheckResult


def test_required_check_failure_emits_the_report_before_exiting(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with (
        patch(
            "punt_vox.cli.doctor.DoctorCheck.run_all",
            return_value=[CheckResult.fail("Daemon: not running")],
        ),
        pytest.raises(typer.Exit) as exc,
    ):
        DoctorCli(OutputFormatter(json_output=True), VoxClientSync(), INSTALLERS).emit()

    assert exc.value.exit_code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["failed"] == 1
    assert payload["checks"][0]["message"] == "Daemon: not running"
