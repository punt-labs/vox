"""Tests for the ``vox call`` group that folds its options into one value."""

from __future__ import annotations

from pathlib import Path

import pytest
import typer
from _cli_text import plain
from typer.testing import CliRunner

from punt_vox.cli.commands.voice_call_group import CallFlagValues, VoiceCallGroup

runner = CliRunner()


def _app(seen: list[CallFlagValues]) -> typer.Typer:
    app = typer.Typer(cls=VoiceCallGroup)

    def call(ctx: typer.Context) -> None:
        values = VoiceCallGroup.values(ctx)
        seen.append(values)
        if ctx.invoked_subcommand is not None:
            values.refuse_for_subcommand()

    def status() -> None:
        """Report the call."""

    app.callback(invoke_without_command=True)(call)
    app.command("status")(status)
    return app


def test_the_callback_reads_every_option_as_one_value(tmp_path: Path) -> None:
    seen: list[CallFlagValues] = []
    script = tmp_path / "turns.jsonl"
    result = runner.invoke(
        _app(seen),
        ["--script", str(script), "--no-brief", "--max-duration", "12.5"],
    )
    assert result.exit_code == 0, result.output
    assert seen == [
        CallFlagValues(
            script=script,
            headset=False,
            aec=False,
            brief=None,
            no_brief=True,
            max_duration=12.5,
        )
    ]


def test_help_lists_the_call_options_before_help() -> None:
    result = runner.invoke(_app([]), ["--help"], terminal_width=200)
    assert result.exit_code == 0, result.output
    text = plain(result.output)
    flags = ("--script", "--headset", "--aec", "--brief", "--no-brief")
    positions = [text.index(flag) for flag in (*flags, "--max-duration")]
    assert positions == sorted(positions)
    assert positions[-1] < text.index("--help")


@pytest.mark.parametrize(
    ("args", "option"),
    [
        (["--headset"], "--headset"),
        (["--aec"], "--aec"),
        (["--no-brief"], "--no-brief"),
        (["--brief", "b.json"], "--brief"),
        (["--max-duration", "5"], "--max-duration"),
    ],
)
def test_a_subcommand_refuses_each_call_option(args: list[str], option: str) -> None:
    seen: list[CallFlagValues] = []
    result = runner.invoke(_app(seen), [*args, "status"])
    assert result.exit_code == 2
    assert option in plain(result.output)
    assert len(seen) == 1
    with pytest.raises(typer.BadParameter, match="applies only to bare") as caught:
        seen[0].refuse_for_subcommand()
    assert caught.value.param_hint == option


def test_a_subcommand_without_call_options_runs() -> None:
    seen: list[CallFlagValues] = []
    result = runner.invoke(_app(seen), ["status"])
    assert result.exit_code == 0, result.output


def test_values_outside_the_group_names_the_mistake() -> None:
    app = typer.Typer()
    raised: list[TypeError] = []

    def call(ctx: typer.Context) -> None:
        try:
            VoiceCallGroup.values(ctx)
        except TypeError as error:
            raised.append(error)

    app.callback(invoke_without_command=True)(call)
    app.command("status")(lambda: None)
    runner.invoke(app, [])
    assert len(raised) == 1
    assert "VoiceCallGroup" in str(raised[0])
