"""Tests for CommandGroups: the sub-apps the root vox app attaches."""

from __future__ import annotations

import typer

from punt_vox.cli.cli_output import CliOutput
from punt_vox.cli.command_groups import CommandGroups
from punt_vox.cli.io import OutputFlags
from punt_vox.core.output_formatter import OutputFormatter


def _output() -> CliOutput:
    formatter = OutputFormatter()
    return CliOutput(formatter, OutputFlags(formatter))


def test_hidden_groups_are_hook_and_worker() -> None:
    app = typer.Typer()
    CommandGroups.register_hidden(app)

    groups = {group.name: group.hidden for group in app.registered_groups}
    assert groups == {"hook": True, "worker": True}


def test_visible_groups_attach_in_help_order() -> None:
    app = typer.Typer()
    CommandGroups(_output()).register(app)

    names = [group.name for group in app.registered_groups]
    assert names == ["music", "rec", "call", "daemon", "desktop"]
