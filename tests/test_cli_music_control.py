"""ProgramControl: one guarded daemon call per music verb, and its report."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
import typer
from _program_fakes import FakeProgramGateway
from typer.testing import CliRunner

from punt_vox.cli.io import OutputFlags
from punt_vox.cli.music import ProgramCli
from punt_vox.cli.music_control import ProgramControl
from punt_vox.cli.music_control_verb import PLAY, PREV, STOP
from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.core.types.programs.control import SelectionRequest
from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.playback_settings import (
    PlaybackSettings,
    SettingsRequest,
)

if TYPE_CHECKING:
    from typer.testing import Result


def _control(
    gateway: FakeProgramGateway,
    *,
    json_output: bool = True,
    kind: Format = Format.PLAYLIST,
) -> ProgramControl:
    formatter = OutputFormatter(json_output=json_output)
    return ProgramControl(formatter, lambda: gateway, kind)


def test_the_kind_is_a_value_that_names_the_group_and_its_settings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    gateway = FakeProgramGateway()
    control = _control(gateway, kind=Format.PODCAST)

    control.setting("shuffle", None)
    assert json.loads(capsys.readouterr().out)["podcast"] == "shuffle"
    assert gateway.calls[0].settings == SettingsRequest(Format.PODCAST)

    control.command(STOP, lambda g: g.stop())
    reply = json.loads(capsys.readouterr().out)
    assert (reply["podcast"], reply["message"]) == ("stop", "Podcast stopped.")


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


_WARNING = "Shuffle is on, but not saved. A restart may turn it off."


def _music(gateway: FakeProgramGateway, *words: str) -> Result:
    """Run ``vox music`` with ``words`` against ``gateway``."""
    formatter = OutputFormatter()
    app = ProgramCli.build_app(formatter, OutputFlags(formatter), lambda: gateway)
    return CliRunner().invoke(app, list(words))


@pytest.mark.parametrize(
    ("words", "line"),
    [
        (("shuffle",), "Shuffle: Off"),
        (("shuffle", "on"), "Shuffle: On"),
        (("repeat",), "Repeat: Off"),
        (("repeat", "on"), "Repeat: On"),
        (("speed",), "Speed: 1.0x"),
        (("speed", "1.25"), "Speed: 1.25x"),
    ],
)
def test_a_setting_is_reported_in_one_line(words: tuple[str, ...], line: str) -> None:
    result = _music(FakeProgramGateway(), *words)

    assert (result.exit_code, result.stdout) == (0, f"{line}\n")


def test_a_setting_without_a_value_changes_nothing() -> None:
    gateway = FakeProgramGateway()

    for name in ("shuffle", "repeat", "speed"):
        _music(gateway, name)

    assert gateway.verbs() == ["playback_settings"] * 3


def test_each_setting_changes_only_its_own_and_can_be_turned_off_again() -> None:
    gateway = FakeProgramGateway()

    for words in (("shuffle", "on"), ("repeat", "on"), ("speed", "1.5")):
        _music(gateway, *words)
    music = gateway.playback_settings(Format.PLAYLIST).settings
    assert music == PlaybackSettings(shuffle=True, repeat=True, speed=1.5)
    book = gateway.playback_settings(Format.AUDIOBOOK).settings
    assert book == PlaybackSettings()

    for words in (("shuffle", "off"), ("repeat", "off"), ("speed", "1")):
        _music(gateway, *words)
    music = gateway.playback_settings(Format.PLAYLIST).settings
    assert music == PlaybackSettings()


@pytest.mark.parametrize(
    "words", [("shuffle", "maybe"), ("repeat", "1"), ("speed", "2"), ("speed", "1.22")]
)
def test_a_value_that_is_not_one_is_a_usage_error(words: tuple[str, str]) -> None:
    gateway = FakeProgramGateway()

    assert _music(gateway, *words).exit_code == 2
    assert gateway.calls == []


def test_a_speed_that_is_not_one_is_told_the_steps() -> None:
    told = _music(FakeProgramGateway(), "speed", "2").stderr

    # The error is drawn in a box, which may break the sentence over two lines.
    words = " ".join(told.replace("│", " ").split())
    assert "1.00 to 1.50 in steps of 0.05" in words


@pytest.mark.parametrize("words", [("shuffle", "on"), ("shuffle",)])
def test_a_setting_that_is_not_saved_warns_when_changed_and_when_read(
    words: tuple[str, ...],
) -> None:
    gateway = FakeProgramGateway(setting_warning=_WARNING)
    gateway.set_shuffle(Format.PLAYLIST, on=True)

    plain = _music(gateway, *words)
    assert (plain.exit_code, plain.stdout) == (0, "Shuffle: On\n")
    assert _WARNING in plain.stderr

    reply = json.loads(_music(gateway, *words, "--json").stdout)
    assert reply == {
        "music": "shuffle",
        "message": "Shuffle: On",
        "shuffle": True,
        "repeat": False,
        "speed": 1.0,
        "warning": _WARNING,
    }


@pytest.mark.parametrize(
    ("verb", "call"), [("back", "skip_back"), ("forward", "skip_forward")]
)
def test_a_skip_makes_its_own_call_and_reports_it(verb: str, call: str) -> None:
    gateway = FakeProgramGateway()

    reply = json.loads(_music(gateway, verb, "--json").stdout)

    assert gateway.verbs() == [call]
    assert (reply["music"], reply["applied"]) == (verb, True)
    assert "10 seconds" in reply["message"]
