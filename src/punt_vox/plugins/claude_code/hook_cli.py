"""CLI boundary for plugin hook commands."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.core.paths import log_dir
from punt_vox.plugins.claude_code.caller_stamp import CallerStamp
from punt_vox.plugins.claude_code.claude_process import ClaudeProcess
from punt_vox.plugins.claude_code.hook_context_relay import HookContextCommand

if TYPE_CHECKING:
    from collections.abc import Callable

LOG_DIR_COMMAND = "_log-dir"


@final
class HookCli:
    """The hook commands that ask voxd nothing, reading payloads one way."""

    __slots__ = ("_read_input",)

    _read_input: Callable[[], dict[str, object]]

    def __new__(cls, read_input: Callable[[], dict[str, object]]) -> Self:
        """Hold *read_input*, the reader every payload comes through."""
        self = super().__new__(cls)
        self._read_input = read_input
        return self

    def app(self) -> typer.Typer:
        """Create the hook group with its lookup, relay and caller commands."""
        app = typer.Typer(
            help="Hook dispatchers (called by hook scripts).",
            no_args_is_help=True,
        )
        app.command(LOG_DIR_COMMAND, hidden=True)(HookCli._print_log_dir)
        app.command("context-event", hidden=True)(
            HookContextCommand(self._read_input).run
        )
        app.command("name-caller")(self._name_caller)
        return app

    def _name_caller(self) -> None:
        """PreToolUse hook: write the calling session into a mic tool call."""
        agent = ClaudeProcess.from_environment().agent_id
        typer.echo(json.dumps(CallerStamp(self._read_input(), agent).answer()))

    @staticmethod
    def _print_log_dir() -> None:
        typer.echo(log_dir())
