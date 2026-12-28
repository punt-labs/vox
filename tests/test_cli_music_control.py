"""ProgramControl: one guarded daemon call per music verb, and its report."""

from __future__ import annotations

import json

import pytest
import typer
from _program_fakes import FakeProgramGateway

from punt_vox.cli.music_control import ProgramControl
from punt_vox.cli.music_control_verb import PLAY, PREV, STOP
from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.core.types.programs.control import SelectionRequest


def _control(
    gateway: FakeProgramGateway, *, json_output: bool = True
) -> ProgramControl:
    return ProgramControl(OutputFormatter(json_output=json_output), lambda: gateway)


def test_read_returns_the_call_result_from_a_fresh_gateway() -> None:
    gateway = FakeProgramGateway()
    assert _control(gateway).read(lambda g: g.catalog()) == ()
    assert gateway.verbs() == ["catalog"]


def test_read_turns_a_daemon_fault_into_a_clean_exit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    gateway = FakeProgramGateway(catalog_error="daemon down")
    with pytest.raises(typer.Exit) as exited:
        _control(gateway).read(lambda g: g.catalog())
    assert exited.value.exit_code == 1
    assert json.loads(capsys.readouterr().out) == {"error": "daemon down"}


def test_guarded_turns_a_value_error_into_a_clean_exit() -> None:
    def bad_pool() -> None:
        raise ValueError("pool must have a non-empty base_prompt")

    with pytest.raises(typer.Exit):
        _control(FakeProgramGateway()).guarded(bad_pool)


def test_command_runs_the_call_and_reports_the_verb(
    capsys: pytest.CaptureFixture[str],
) -> None:
    gateway = FakeProgramGateway()
    _control(gateway, json_output=False).command(STOP, lambda g: g.stop())
    assert gateway.verbs() == ["stop"]
    assert capsys.readouterr().out.strip()


def test_replay_last_with_no_history_fails_with_the_saved_albums(
    capsys: pytest.CaptureFixture[str],
) -> None:
    gateway = FakeProgramGateway(select_error="nothing has played yet")
    with pytest.raises(typer.Exit):
        _control(gateway).replay_last(PLAY, SelectionRequest())
    assert gateway.verbs() == ["select", "catalog"]
    assert "nothing has played yet" in json.loads(capsys.readouterr().out)["error"]


def test_replay_last_keeps_the_first_error_when_the_catalog_also_fails(
    capsys: pytest.CaptureFixture[str],
) -> None:
    gateway = FakeProgramGateway(
        select_error="nothing has played yet", catalog_error="daemon down"
    )
    with pytest.raises(typer.Exit):
        _control(gateway).replay_last(PLAY, SelectionRequest())
    assert json.loads(capsys.readouterr().out) == {"error": "nothing has played yet"}


def test_prev_is_worded_for_the_first_track_too() -> None:
    # On the first track prev starts it again, so no phrase may claim a move.
    assert PREV.phrase == "Previous."
