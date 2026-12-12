"""Dial voxd's voice call and report failures before live status polling."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final
from uuid import uuid4

import typer

from punt_vox.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.commands.voice_call_brief_guard import BriefGuard
from punt_vox.commands.voice_call_context import ContextNotice
from punt_vox.commands.voice_call_detach import (
    CallDetach,
    DetachSignalError,
    StopSignals,
)
from punt_vox.commands.voice_call_follow import CallFollower

if TYPE_CHECKING:
    from punt_vox.commands.voice_call_control import CallControl
    from punt_vox.commands.voice_call_status import CallStatusView

__all__ = ["CallStartup"]


@final
class CallStartup:
    """Start dialing and hand control to the follower once voxd answers."""

    __slots__ = ("_control", "_follower")
    _control: CallControl
    _follower: CallFollower

    def __new__(cls, control: CallControl, follower: CallFollower) -> Self:
        """Bind the RPC client and the follower for this CLI invocation."""
        self = super().__new__(cls)
        self._control = control
        self._follower = follower
        return self

    def start(self, fields: dict[str, object], notice: str = "") -> None:
        """Dial with the caller's input and echo protection options.

        The call's ID is printed first, before voxd is asked, so a session that
        is closed or interrupted still knows the call it can ask about. *notice*
        says what a brief sent, so it follows only once voxd accepted the start.

        A call placed with a brief whose status carries no handoff was not
        briefed: an old voxd ignores the field. That is a failure, never a call
        the session waits on for answers that cannot come.
        """
        call_id = uuid4().hex
        typer.echo(f"call: {call_id}")
        try:
            started = self._begin(call_id, fields)
        except KeyboardInterrupt:
            # voxd may already be dialing the call this request asked for.
            self._follower.finish(self._follower.hang_up(call_id))
            return
        if started.failed:
            typer.echo("Call unavailable", err=True)
            self._follower.finish(started)
            return
        notices = "\n".join(filter(None, (ContextNotice.of(fields, started), notice)))
        self._follow(call_id, started, BriefGuard(fields), notices)

    def _follow(
        self, call_id: str, started: CallStatusView, guard: BriefGuard, notice: str
    ) -> None:
        """Follow an accepted start to its end, failing a brief voxd ignored."""
        if guard.is_unbriefed(started):
            guard.announce()
            self._follower.finish(self._follower.hang_up(call_id))
            raise typer.Exit(1)
        if notice:
            typer.echo(notice)
        ended = self._follower.until_end(started)
        self._follower.finish(ended)
        guard.require(ended)

    def _left_while_placing(
        self, detach: CallDetach, error: DetachSignalError
    ) -> typer.Exit:
        """Say where a call stands after a stop signal cut off its start.

        The call that voxd may be dialing is not hung up; a call that already
        ended has its report printed first.
        """
        code = 128 + error.arrived
        ended = self._follower.probe(detach, error.arrived.name, code)
        self._follower.finish(ended)
        return typer.Exit(code)

    def _begin(self, call_id: str, fields: dict[str, object]) -> CallStatusView:
        """Send the start request and surface a refusal without polling.

        A stop signal is a supervisor's, not a caller's: the call is left to
        voxd, and voxd is asked where it stands.
        """
        try:
            return CallFollower.run(
                StopSignals().guard(
                    self._control.request("start_scoped", **fields, call_id=call_id)
                )
            )
        except DetachSignalError as error:
            raise self._left_while_placing(CallDetach(call_id), error) from None
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            typer.echo(f"Call unavailable: {exc}", err=True)
            raise typer.Exit(1) from None
