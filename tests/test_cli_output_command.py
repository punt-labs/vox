"""OutputCommand: the shared output flags on a verb, applied before it runs."""

from __future__ import annotations

import json
import re

import typer
from typer.testing import CliRunner

from punt_vox.cli_io import OutputFlags
from punt_vox.cli_output_command import OutputCommand
from punt_vox.output_formatter import OutputFormatter

# Typer forces a color terminal under GITHUB_ACTIONS, so CI help is styled.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _app(formatter: OutputFormatter, seen: list[dict[str, object]]) -> typer.Typer:
    flags = OutputFlags(formatter)
    app = typer.Typer()

    def greet(name: str = "world") -> None:
        seen.append({"name": name})
        formatter.emit({"hello": name}, f"hello {name}")

    app.command(
        "greet", cls=OutputCommand, context_settings=OutputCommand.context(flags)
    )(greet)

    @app.callback()
    def _root() -> None: ...

    return app


def test_json_after_the_verb_selects_json_output() -> None:
    seen: list[dict[str, object]] = []
    result = CliRunner().invoke(
        _app(OutputFormatter(), seen), ["greet", "--name", "vox", "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"hello": "vox"}
    assert seen == [{"name": "vox"}]


def test_without_flags_the_verb_prints_text() -> None:
    seen: list[dict[str, object]] = []
    result = CliRunner().invoke(_app(OutputFormatter(), seen), ["greet"])
    assert result.exit_code == 0, result.output
    assert result.stdout == "hello world\n"


def test_quiet_suppresses_text_output() -> None:
    seen: list[dict[str, object]] = []
    result = CliRunner().invoke(_app(OutputFormatter(), seen), ["greet", "-q"])
    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert seen == [{"name": "world"}]


def test_verbose_with_quiet_is_refused_before_the_verb_runs() -> None:
    seen: list[dict[str, object]] = []
    result = CliRunner().invoke(_app(OutputFormatter(), seen), ["greet", "-v", "-q"])
    assert result.exit_code != 0
    assert "mutually exclusive" in result.output
    assert seen == []


def test_help_lists_the_output_flags_after_the_verb_options() -> None:
    result = CliRunner().invoke(
        _app(OutputFormatter(), []), ["greet", "--help"], terminal_width=200
    )
    assert result.exit_code == 0, result.output
    text = _ANSI.sub("", result.output)
    for flag in ("--name", "--json", "--verbose", "--quiet"):
        assert flag in text
    assert text.index("--name") < text.index("--json")
    assert text.index("--quiet") < text.index("--help")
    assert "completion" not in text


def test_a_verb_registered_without_the_flags_names_the_mistake() -> None:
    app = typer.Typer()
    seen: list[str] = []
    app.command("greet", cls=OutputCommand)(lambda: seen.append("ran"))

    @app.callback()
    def _root() -> None: ...

    result = CliRunner().invoke(app, ["greet"])
    assert isinstance(result.exception, TypeError)
    assert "greet" in str(result.exception)
    assert "OutputCommand.context" in str(result.exception)
    assert seen == []
