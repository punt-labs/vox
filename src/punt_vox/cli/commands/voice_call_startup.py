"""Dial voxd's voice call and report failures before live status polling."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final
from uuid import uuid4

import typer

from punt_vox.cli.commands.voice_call_placement import CallPlacement

if TYPE_CHECKING:
    from punt_vox.cli.commands.voice_call_control import CallControl
    from punt_vox.cli.commands.voice_call_follow import CallFollower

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
        CallPlacement(self._control, self._follower, call_id).run(fields, notice)
