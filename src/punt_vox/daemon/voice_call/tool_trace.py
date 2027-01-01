"""Trace what a tool told the agent, keeping prompts and worker text out."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, cast, final

from punt_vox.daemon.voice_call.call_log import CallLog

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.voice_agent.events import ClientToolCall
    from punt_vox.daemon.voice_agent.trace import EventTrace

    type Reply = dict[str, object]  # A tool's JSON answer; each tool has its own.

__all__ = ["ToolTrace"]


@final
class ToolTrace:
    """Write the trace note a successful tool result earns, if it earns one."""

    __slots__ = ("_trace",)
    _trace: EventTrace

    def __new__(cls, trace: EventTrace) -> Self:
        """Bind the call's trace."""
        self = super().__new__(cls)
        self._trace = trace
        return self

    def record(self, call: ClientToolCall, result: str) -> None:
        """Trace a steer receipt, a worker start, a status reading or a note's kind.

        A note that cannot be written is logged, never raised: the trace is a
        record of the call, and losing it must not cost the call an answer.
        """
        writers: dict[str, Callable[[ClientToolCall, Reply], None]] = {
            "steer_worker": self._receipt,
            "start_worker": self._started,
            "worker_status": self._status,
            "note_handoff": self._noted,
        }
        if (write := writers.get(call.tool_name)) is None:
            return
        try:
            reply: object = json.loads(result)
            if isinstance(reply, dict) and reply:
                write(call, cast("Reply", reply))
        except (OSError, ValueError, AttributeError) as exc:
            CallLog.untraced(call.tool_name, exc)

    def _started(self, call: ClientToolCall, started: Reply) -> None:
        """Trace which worker a start created; its task is the person's words."""
        worker_id = started.get("worker_id")
        if not isinstance(worker_id, str):
            return
        self._trace.record(
            "note",
            "worker_started",
            {"tool_call_id": call.tool_call_id, "worker_id": worker_id},
        )

    def _noted(self, call: ClientToolCall, recorded: Reply) -> None:
        """Trace what kind of note was recorded; its words are the person's."""
        self._trace.record(
            "note",
            "handoff_note",
            {
                "tool_call_id": call.tool_call_id,
                "kind": call.parameters.get("kind"),
                "note": recorded.get("note"),
            },
        )

    def _receipt(self, call: ClientToolCall, receipt: Reply) -> None:
        """Trace a steer's receipt."""
        if receipt.get("choice") in ("approve", "deny"):
            receipt["prompt_seq"] = call.parameters.get("prompt_seq")
        self._trace.record("note", "worker_steer_receipt", receipt)

    def _status(self, _call: ClientToolCall, status: Reply) -> None:
        """Trace the worker, state, lifecycle and activity, minus worker text."""
        activity = status.get("activity")
        if isinstance(activity, dict):
            seen = dict(cast("dict[str, object]", activity))
            if isinstance(failure := seen.get("open_failure"), dict):
                seen["open_failure"] = {
                    "tool": cast("dict[str, object]", failure).get("tool", "")
                }
            activity = seen
        self._trace.record(
            "note",
            "worker_status_result",
            {
                "worker_id": status.get("worker_id"),
                "state": status.get("state"),
                "lifecycle": status.get("lifecycle"),
                "activity": activity,
            },
        )
