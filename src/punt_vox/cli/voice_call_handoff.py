"""The ``vox call handoff`` command: read a briefed call's handoff by call ID."""

from __future__ import annotations

import asyncio
from typing import Annotated, Final, Self, final

import typer

from punt_vox.cli.commands.voice_call_control import CallControl
from punt_vox.cli.commands.voice_call_handoff import HandoffView
from punt_vox.cli.commands.voice_call_seal import SealWait
from punt_vox.cli.io import OutputFlags
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.output_formatter import OutputFormatter

__all__ = ["HandoffCli"]

_NOT_FINAL: Final = 3  # 1 is a failure and 2 a usage error.

_CallIdOpt = Annotated[
    str,
    typer.Option("--call-id", help="The ID `vox call` printed as `call: ID`."),
]
_JsonOutput = Annotated[bool, typer.Option("--json", help="Output JSON.")]
_Verbose = Annotated[
    bool, typer.Option("--verbose", "-v", help="Enable debug logging.")
]
_Quiet = Annotated[
    bool, typer.Option("--quiet", "-q", help="Suppress non-JSON output.")
]


@final
class HandoffCli:
    """Read one call's handoff from voxd, waiting while the call still runs."""

    __slots__ = ("_control", "_flags", "_formatter")
    _control: CallControl
    _flags: OutputFlags
    _formatter: OutputFormatter

    def __new__(
        cls, output: tuple[OutputFormatter, OutputFlags] | None, control: CallControl
    ) -> Self:
        """Read handoffs through *control*; use the root's output pair, or a new one."""
        self = super().__new__(cls)
        self._control = control
        if output is None:
            formatter = OutputFormatter()
            output = (formatter, OutputFlags(formatter))
        self._formatter, self._flags = output
        return self

    def handoff(
        self,
        call_id: _CallIdOpt,
        *,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Print what the person said on a briefed call, once it is sealed.

        Waits up to 30 seconds while the call runs. A handoff still collecting
        after the wait is printed and exits 3, so a script never takes it for
        final. The ID is required: there is no current call, so another
        session's handoff is never read.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        payload, view = self._read(call_id)
        self._formatter.emit(payload, "\n".join(view.lines(call_id, running=True)))
        if not view.sealed:
            raise typer.Exit(_NOT_FINAL)

    def _read(self, call_id: str) -> tuple[object, HandoffView]:
        try:
            payload = asyncio.run(self._sealed(self._control, call_id))
            return payload, HandoffView(payload)
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            self._formatter.error(str(exc), f"Call unavailable: {exc}")
            raise typer.Exit(1) from None

    @staticmethod
    async def _sealed(control: CallControl, call_id: str) -> object:
        first = await control.handoff(call_id)
        return await SealWait.while_running().until(
            first,
            lambda: control.handoff(call_id),
            lambda payload: HandoffView(payload).sealed,
        )
