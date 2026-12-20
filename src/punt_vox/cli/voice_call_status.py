"""The on-demand ``vox call status`` command."""

from __future__ import annotations

from typing import Annotated, Self, final

import typer

from punt_vox.cli.commands.voice_call import VoiceCall
from punt_vox.cli.commands.voice_call_status import CallStatusView
from punt_vox.cli.io import OutputFlags
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.output_formatter import OutputFormatter

__all__ = ["CallStatusCli"]

_JsonOutput = Annotated[bool, typer.Option("--json", help="Output JSON.")]
_Verbose = Annotated[
    bool, typer.Option("--verbose", "-v", help="Enable debug logging.")
]
_Quiet = Annotated[
    bool, typer.Option("--quiet", "-q", help="Suppress non-JSON output.")
]


@final
class CallStatusCli:
    """Read one daemon status snapshot and format it for the CLI."""

    __slots__ = ("_call", "_flags", "_formatter")
    _call: VoiceCall
    _flags: OutputFlags
    _formatter: OutputFormatter

    def __new__(
        cls, output: tuple[OutputFormatter, OutputFlags] | None, call: VoiceCall
    ) -> Self:
        """Read *call*'s status; use the root's output pair, or a new pair."""
        self = super().__new__(cls)
        self._call = call
        if output is None:
            formatter = OutputFormatter()
            output = (formatter, OutputFlags(formatter))
        self._formatter, self._flags = output
        return self

    def status(
        self,
        *,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Show voxd's call: state, tool calls, transcript so far."""
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        try:
            payload = self._call.status_snapshot()
            view = CallStatusView(payload)
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            self._formatter.error(str(exc), f"Call unavailable: {exc}")
            raise typer.Exit(1) from None
        self._formatter.emit(payload, "\n".join([view.line(), *view.report()]))
