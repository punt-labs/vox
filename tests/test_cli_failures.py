"""Tests for the CLI failure boundary."""

from __future__ import annotations

import json

import pytest
import typer
from typer._click.exceptions import UsageError

from punt_vox.cli.failures import CliFailures


def test_unrelated_decode_errors_are_not_presented_as_config_errors() -> None:
    failure = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
    with (
        pytest.raises(UnicodeDecodeError) as caught,
        CliFailures(json_output=True).report(),
    ):
        raise failure

    assert caught.value is failure


def test_text_mode_leaves_a_usage_error_to_the_parser() -> None:
    failure = UsageError("no such option: --nope")
    with (
        pytest.raises(UsageError) as caught,
        CliFailures(json_output=False).report(),
    ):
        raise failure

    assert caught.value is failure


def test_json_mode_reports_a_usage_error_as_json(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with (
        pytest.raises(typer.Exit) as caught,
        CliFailures(json_output=True).report(),
    ):
        raise UsageError("no such option: --nope")

    assert caught.value.exit_code == 2
    assert "no such option: --nope" in json.dumps(json.loads(capsys.readouterr().out))
