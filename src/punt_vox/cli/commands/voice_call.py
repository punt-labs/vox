"""``vox call``: a thin client of voxd's voice call RPCs.

voxd owns the ElevenLabs conversation, the boss tools and the workers they
start, so the call and its workers outlive this process. This client starts
the call and hands it to ``CallFollower`` to show until it ends.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.cli.commands.voice_call_follow import CallFollower
from punt_vox.cli.commands.voice_call_session import CallSession
from punt_vox.cli.commands.voice_call_startup import CallStartup
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from punt_vox.cli.commands.voice_call_control import CallControl
    from punt_vox.cli.commands.voice_call_options import VoiceCallOptions

__all__ = ["VoiceCall"]

_POLL_INTERVAL_S = 0.5


@final
class VoiceCall:
    """Start, follow, inspect and stop the daemon's voice call."""

    __slots__ = ("_control", "_poll_s")
    _control: CallControl
    _poll_s: float

    def __new__(cls, control: CallControl, poll_s: float = _POLL_INTERVAL_S) -> Self:
        """Drive the call through *control*; *poll_s* paces the live status line."""
        self = super().__new__(cls)
        self._control = control
        self._poll_s = poll_s
        return self

    def start(self, options: VoiceCallOptions) -> None:
        """Start a call (mic or recorded turns) and follow it to its end.

        Raises:
            typer.Exit: Exit 1 when voxd refuses or the call fails; see
                ``CallPlacement`` for a lost status or an interrupt, and
                ``CallFollower.hang_up`` for Ctrl-C while the call starts.
        """
        follower = CallFollower(self._control, self._poll_s)
        fields = {**options.wire(), **CallSession.from_environment().wire()}
        CallStartup(self._control, follower).start(fields, options.notice())

    def stop(self) -> None:
        """Stop the running call; refuse when no call is running.

        Raises:
            typer.BadParameter: When no voice call is running.
        """
        status = self._run(self._control.request("status"))
        if not status.running:
            raise typer.BadParameter("no call is active")
        self._run(self._control.request("stop_scoped", call_id=status.call_id))
        typer.echo("Stopping the call.")

    def status_snapshot(self) -> object:
        """Read one status payload, leaving error formatting to the caller."""
        return asyncio.run(self._control.status_snapshot())

    def teardown(self) -> None:
        """Remove only the managed agent and tools, not calls or workers."""
        self._run(self._control.teardown())
        typer.echo("The next vox call will provision a new agent.")

    @staticmethod
    def _run[T](request: Coroutine[object, object, T]) -> T:
        """Run one coroutine, turning an unreachable or refusing daemon into exit 1."""
        try:
            return asyncio.run(request)
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            typer.echo(f"Call unavailable: {exc}", err=True)
            raise typer.Exit(1) from None
