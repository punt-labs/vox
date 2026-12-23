"""Render voxd's ``call_status`` for a person watching a terminal."""

from __future__ import annotations

from typing import Required, Self, TypedDict, cast, final

from punt_vox.cli.commands.voice_call_handoff import HandoffView
from punt_vox.cli.commands.voice_call_turns import CallTurns
from punt_vox.cli.commands.voice_call_wire_line import WireLine
from punt_vox.core.client_errors import VoxdProtocolError

__all__ = ["CallStatusView"]

_STATES = frozenset({"idle", "connecting", "live", "ended", "failed"})


class _CallStatus(TypedDict, total=False):
    """The fields of voxd's ``call_status`` result this view reads."""

    state: Required[str]
    call_id: str
    trace: str
    error: str | None  # None unless the call failed.
    notes: list[str]  # Non-fatal output-device degradations.
    ended_by: str | None  # None until the call ended without failing.
    transcript: list[object]
    tool_calls: list[object]
    handoff: dict[str, object]  # Present only on a briefed call.
    context: Required[str]  # Present on the status of any call that started.


@final
class CallStatusView:
    """One ``call_status`` snapshot: the live line and the end-of-call report."""

    __slots__ = ("_status",)
    _status: _CallStatus

    def __new__(cls, status: object) -> Self:
        """Wrap a ``call_status`` result.

        Raises:
            VoxdProtocolError: If the state or a supplied call ID is invalid.
        """
        fields = cast("dict[str, object]", status) if isinstance(status, dict) else {}
        if fields.get("state") not in _STATES:
            raise VoxdProtocolError(f"Unexpected call status: {status!r}")
        call_id = fields.get("call_id")
        if "call_id" in fields and (
            not isinstance(call_id, str) or not call_id.strip()
        ):
            raise VoxdProtocolError("Invalid call ID in voxd status")
        if "handoff" in fields:
            HandoffView(fields["handoff"])
        self = super().__new__(cls)
        self._status = cast("_CallStatus", fields)
        return self

    @property
    def handoff(self) -> HandoffView | None:
        """Return the briefed call's handoff, or None when it had no brief."""
        wire = self._status.get("handoff")
        return None if wire is None else HandoffView(wire)

    @property
    def context(self) -> str:
        """Return the context mode voxd gave the call."""
        return self._status["context"]

    @property
    def state(self) -> str:
        """Return the call state: idle, connecting, live, ended or failed."""
        return self._status["state"]

    @property
    def running(self) -> bool:
        """Return whether the call has not ended yet."""
        return self.state in {"connecting", "live"}

    @property
    def failed(self) -> bool:
        """Return whether the call ended in a failure."""
        return self.state == "failed"

    @property
    def call_id(self) -> str:
        """Return the call's identifier, or empty when not provided."""
        return self._status.get("call_id", "")

    @property
    def trace(self) -> str:
        """Return the call's trace file, which names one call; empty when idle."""
        return str(self._status.get("trace", ""))

    @property
    def ended_by(self) -> str:
        """Return who ended the call (agent, peer or caller) once it has ended.

        The daemon records the agent's end_call before the provider closes
        the conversation, so a live call can already name the agent; the
        view says nothing until the state is ended.
        """
        who = self._status.get("ended_by")
        return who if self.state == "ended" and isinstance(who, str) else ""

    def line(self) -> str:
        """Return the live line: state, who ended the call, tool calls, last turn."""
        state = f"call {self.state}"
        turns = CallTurns(self._status)
        parts = [
            f"{state} by {self.ended_by}" if self.ended_by else state,
            f"{turns.tool_count()} tool calls",
        ]
        if last := turns.last():
            parts.append(last)
        return " | ".join(parts)

    def report(self) -> list[str]:
        """Return the end-of-call lines: turns, tools, error, trace, handoff."""
        lines = CallTurns(self._status).lines()
        if self.ended_by:
            lines.append(f"ended by {WireLine(self.ended_by).line()}")
        lines.extend(
            f"note: {WireLine(note).line()}" for note in self._status.get("notes", [])
        )
        if error := self._status.get("error"):
            lines.append(f"error: {WireLine(error).line()}")
        if self.trace:
            lines.append(f"trace: {WireLine(self.trace).path()}")
        if (handoff := self.handoff) is not None:
            lines.extend(handoff.lines(self.call_id, running=self.running))
        return lines
