"""Curated hook projection and durable restart ordering."""

from __future__ import annotations

from typing import Self, TypedDict, final

from punt_vox.core.hook_context_projection import HookToolResult
from punt_vox.daemon.hook_decision_types import PendingDecision
from punt_vox.daemon.hook_gaps import HookGapReport
from punt_vox.daemon.hook_tool_history import ToolHistoryCheckpoint


class HookContextSnapshot(TypedDict):
    """Bounded view of one live hook session."""

    session_started: bool
    goal: str | None  # None until a nonempty prompt arrives.
    active_files: list[str]
    in_flight_tool: str | None  # None when the worker is between tools.
    last_results: list[HookToolResult]
    open_failure: HookToolResult | None  # None when no failure is unresolved.
    last_assistant_message: str | None  # None until a nonempty Stop message arrives.
    gaps: HookGapReport
    pending_decision: PendingDecision | None  # None when no question is outstanding.
    prompt_epoch: int
    turn_seq: int  # Newest prompt or tool event; a Stop after it ends the turn.
    last_event_at: float  # Epoch seconds of the newest worker hook; 0.0 if none.


class WorkerHookCheckpoint(HookContextSnapshot):
    """Add ordering metadata to the durable managed-worker projection."""

    result_seq: int
    worker_seq: int
    goal_seq: int
    prompt_seq: int  # Newest prompt of any text; an empty one still ends a tool.
    tool_history_checkpoint: ToolHistoryCheckpoint


@final
class CheckpointOrdering:
    """One checkpoint's durable ordering fields, checked before it becomes live."""

    __slots__ = ("_highest_seen", "_sequences")
    _sequences: tuple[int, ...]
    _highest_seen: int

    def __new__(cls, checkpoint: WorkerHookCheckpoint) -> Self:
        """Hold the checkpoint's sequence fields and the highest one it observed."""
        self = super().__new__(cls)
        self._sequences = (
            checkpoint["worker_seq"],
            checkpoint["prompt_epoch"],
            checkpoint["result_seq"],
            checkpoint["goal_seq"],
            checkpoint["prompt_seq"],
        )
        self._highest_seen = checkpoint["gaps"]["highest_seen"]
        return self

    def validate(self) -> None:
        """Refuse invalid sequence values without mutating the projection."""
        if not all(
            type(seq) is int and 0 <= seq <= self._highest_seen
            for seq in self._sequences
        ):
            raise ValueError("Invalid worker hook checkpoint ordering")
