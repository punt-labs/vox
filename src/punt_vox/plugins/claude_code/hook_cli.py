"""CLI boundary for plugin hook commands."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.core.paths import log_dir
from punt_vox.plugins.claude_code.hook_context_relay import HookContextCommand

if TYPE_CHECKING:
    from collections.abc import Callable

LOG_DIR_COMMAND = "_log-dir"


@final
class HookCli:
    """The hook group's internal commands, reading payloads through one reader."""

    __slots__ = ("_read_input",)

    _read_input: Callable[[], dict[str, object]]

    def __new__(cls, read_input: Callable[[], dict[str, object]]) -> Self:
        """Hold *read_input*, the reader the context relay takes its payload from."""
        self = super().__new__(cls)
        self._read_input = read_input
        return self

    def app(self) -> typer.Typer:
        """Create the hook group with its lookup and context relay commands."""
        app = typer.Typer(
            help="Hook dispatchers (called by hook scripts).",
            no_args_is_help=True,
        )
        app.command(LOG_DIR_COMMAND, hidden=True)(HookCli._print_log_dir)
        app.command("context-event", hidden=True)(
            HookContextCommand(self._read_input).run
        )
        return app

    @staticmethod
    def _print_log_dir() -> None:
        typer.echo(log_dir())
