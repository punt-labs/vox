"""How one voice call ended, summarized the way its log line reads."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.end_reason import EndReason

__all__ = ["CallEnd", "CallOutcome", "CallState"]

_HUNG_UP: Final = "the caller hung up before the agent closed the call"

type CallState = Literal["connecting", "live", "ended", "failed"]


class CallEnd(StrEnum):
    """Who ended a call that ended without failing."""

    AGENT = "agent"  # The agent ran its built-in end_call tool.
    PEER = "peer"  # ElevenLabs closed the conversation.
    CALLER = "caller"  # call_stop, or the daemon cancelling the call.


@dataclass(frozen=True, slots=True)
class CallOutcome:
    """How a call ended."""

    state: CallState
    error: str | None  # None unless the call failed.
    tool_calls: int
    ended_by: CallEnd | None = None  # None until the call ended, and for a failure.
    reason: EndReason | None = None  # None unless the daemon ended the call.

    def __str__(self) -> str:
        """Read as ``<state>[ by <who>], <n> tool call(s)``."""
        plural = "" if self.tool_calls == 1 else "s"
        ending = (
            self.state if self.ended_by is None else f"{self.state} by {self.ended_by}"
        )
        return f"{ending}, {self.tool_calls} tool call{plural}"

    @property
    def error_note(self) -> str:
        """Return ``, error <error>`` for a failed call, else nothing."""
        return "" if self.error is None else f", error {self.error}"

    @property
    def reason_note(self) -> str:
        """Return ``, reason <reason>`` when the daemon ended the call, else nothing."""
        return "" if self.reason is None else f", reason {self.reason}"

    def partial_reason(
        self, unanswered: list[str], *, is_stored: bool = True
    ) -> str | None:
        """Return the first thing that makes a handoff partial; ``None``: complete.

        Args:
            unanswered: The asked questions nobody answered or postponed.
            is_stored: Whether the handoff file holds the latest notes.
        """
        if self.state == "failed":
            return f"the call failed: {self.error}"
        if self.ended_by is not CallEnd.AGENT:
            return _HUNG_UP
        if unanswered:
            return f"questions not answered: {', '.join(unanswered)}"
        if not is_stored:
            return "the handoff file could not be written, so its notes may be lost"
        return None
