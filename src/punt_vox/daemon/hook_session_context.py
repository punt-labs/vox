"""One session projection, independent of store eviction and admission."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.hook_context_projection import HOOK_TOOL_EVENTS, HookText
from punt_vox.daemon.hook_exchanges import Exchange
from punt_vox.daemon.hook_gaps import HookGaps
from punt_vox.daemon.hook_snapshot import require_checkpoint_order
from punt_vox.daemon.hook_tool_history import HookToolHistory
from punt_vox.daemon.hook_turns import HookTurns

if TYPE_CHECKING:
    from punt_vox.daemon.hook_decision_types import PendingDecision
    from punt_vox.daemon.hook_snapshot import HookContextSnapshot, WorkerHookCheckpoint

__all__ = ["HookDecisions", "HookInputHistory", "SessionContext"]

_TEXT_EVENTS: Final = frozenset({"UserPromptSubmit", "Stop"})


@final
class HookInputHistory:
    """Retain the newest submitted inputs independently of turn completion."""

    __slots__ = ("_inputs",)
    _inputs: dict[int, str]
    LIMIT = 32

    def __new__(cls) -> Self:
        """Create an empty receipt window."""
        self = super().__new__(cls)
        self._inputs = {}
        return self

    def ingest(self, sequence: int, prompt: object) -> None:
        """Keep the first observation of each retained sequence."""
        self._inputs.setdefault(sequence, HookText(prompt).clip())
        if len(self._inputs) > self.LIMIT:
            del self._inputs[min(self._inputs)]

    def last(self) -> tuple[int, str]:
        """Return a zero cursor until any input has been observed."""
        sequence = max(self._inputs, default=0)
        return sequence, self._inputs.get(sequence, "")

    def since(self, baseline: int) -> list[tuple[int, str]]:
        """Return retained receipts strictly newer than the caller's cursor."""
        return [
            (seq, text) for seq, text in sorted(self._inputs.items()) if seq > baseline
        ]


@final
class HookDecisions:
    """Ignore stale events when tracking a worker's outstanding question."""

    __slots__ = ("_epoch", "_high", "_pending", "_receipts")
    _epoch: int
    _high: int
    _pending: PendingDecision | None  # None when no decision is outstanding.
    _receipts: deque[tuple[int, int]]

    def __new__(cls) -> Self:
        """Create an empty question and acknowledgement window."""
        self = super().__new__(cls)
        self._epoch = 0
        self._high = 0
        self._pending = None
        self._receipts = deque(maxlen=64)
        return self

    def notification(self, seq: int, payload: dict[str, object]) -> None:
        """Fold a Notification hook: a permission or idle prompt is a question."""
        if not self._admit(seq):
            return
        kind = payload.get("notification_type")
        if kind in {"permission_prompt", "idle_prompt"}:
            self._epoch = seq
            self._pending = {
                "notification_type": str(kind),
                "message": HookText(payload.get("message")).clip(),
                "seq": seq,
            }

    def stop(self, seq: int) -> None:
        """Fold a Stop hook: it answers any question and starts a prompt epoch."""
        if self._admit(seq):
            self._pending = None
            self._epoch = seq

    def progress(self, seq: int) -> None:
        """Fold any other worker hook: it answers any outstanding question."""
        if self._admit(seq):
            self._pending = None

    def _admit(self, seq: int) -> bool:
        """Take a newer hook as the high-water mark; it acknowledges a permission.

        Return False for a stale hook, which changes nothing.
        """
        if seq <= self._high:
            return False
        self._high = seq
        if (
            self._pending is not None
            and self._pending["notification_type"] == "permission_prompt"
        ):
            self._receipts.append((self._pending["seq"], seq))
        return True

    def pending(self) -> PendingDecision | None:
        """Return a detached view, or None when the worker can proceed."""
        return self._pending.copy() if self._pending is not None else None

    def restore(self, checkpoint: WorkerHookCheckpoint) -> None:
        """Resume the last decision without manufacturing an input receipt."""
        self._high = checkpoint["worker_seq"]
        self._epoch = checkpoint["prompt_epoch"]
        self._pending = checkpoint["pending_decision"]

    @property
    def latest(self) -> int:
        """Return the newest admitted worker hook, even without a pending question."""
        return self._high

    @property
    def prompt_epoch(self) -> int:
        """Keep one identity until the next admitted result or decision prompt."""
        return self._epoch

    def baseline(self) -> int:
        """Return the newest event only while waiting for a permission choice."""
        return (
            self._high
            if self._pending is not None
            and self._pending["notification_type"] == "permission_prompt"
            else 0
        )

    def receipts(self, baseline: int) -> list[int]:
        """Only accept progress from a question already present at delivery."""
        return [seq for question, seq in self._receipts if question <= baseline < seq]


@final
class SessionContext:
    """Bounded per-session view, ordered by sender sequence rather than arrival."""

    __slots__ = (
        "_decisions",
        "_gaps",
        "_input",
        "_last_event_at",
        "_started",
        "_tools",
        "_turns",
    )
    _decisions: HookDecisions
    _input: HookInputHistory
    _gaps: HookGaps
    _last_event_at: float
    _started: bool
    _tools: HookToolHistory
    _turns: HookTurns

    def __new__(cls) -> Self:
        """Create a new view for a session with at least one live event."""
        self = super().__new__(cls)
        self._decisions = HookDecisions()
        self._gaps = HookGaps()
        self._input = HookInputHistory()
        self._last_event_at = 0.0
        self._started = False
        self._tools = HookToolHistory()
        self._turns = HookTurns()
        return self

    def ingest(
        self,
        sequence: int,
        event: str,
        payload: dict[str, object],
        *,
        worker_input: bool = False,
        at: float = 0.0,
    ) -> None:
        """Fold a fresh event; duplicates must not change the projection.

        ``at`` is when voxd received it; only worker hooks move the clock.
        """
        gaps_before = self._gaps.state()
        is_new = self._gaps.observe(sequence)
        if worker_input:
            self._worker_event(sequence, event, payload, at=at if is_new else 0.0)
        if is_new:
            self._fold(sequence, event, payload)
        if (is_new and event in _TEXT_EVENTS) or self._gap_shrunk(gaps_before):
            self._turns.settle(self._gaps.has_missing_between)

    def _gap_shrunk(self, before: tuple[int, int]) -> bool:
        """Return whether an event closed or expired a gap since ``before``.

        That is what can release an older reply: opening a gap frees nothing.
        """
        missing, expired = self._gaps.state()
        return missing < before[0] or expired > before[1]

    def _fold(self, sequence: int, event: str, payload: dict[str, object]) -> None:
        match event:
            case "SessionStart":
                self._started = True
            case "UserPromptSubmit":
                self._turns.prompt(sequence, payload.get("prompt"))
            case "Stop":
                self._turns.stop(sequence, payload.get("last_assistant_message"))
            case _ if event in HOOK_TOOL_EVENTS:
                self._tools.ingest(sequence, event, payload)
            case _:
                pass

    def _worker_event(
        self, sequence: int, event: str, payload: dict[str, object], *, at: float
    ) -> None:
        # ``at`` is 0.0 for a retried hook, which says nothing about silence.
        self._last_event_at = max(self._last_event_at, at)
        if event == "UserPromptSubmit":
            self._input.ingest(sequence, payload.get("prompt"))
        match event:
            case "Notification":
                self._decisions.notification(sequence, payload)
            case "Stop":
                self._decisions.stop(sequence)
            case _:
                self._decisions.progress(sequence)

    @property
    def decisions(self) -> HookDecisions:
        """Expose decision operations without exposing mutable snapshot fields."""
        return self._decisions

    def exchanges(self) -> tuple[Exchange, ...]:
        """Return the recent exchanges, oldest first; never persisted."""
        return self._turns.exchanges()

    def last_input(self) -> tuple[int, str]:
        """Input acknowledgement is independent of Stop and turn completion."""
        return self._input.last()

    @property
    def result_sequence(self) -> int:
        """Identify the last nonempty completed turn."""
        return self._turns.assistant[0]

    def checkpoint(self) -> WorkerHookCheckpoint:
        """Retain the sequence identities needed when the live store restarts."""
        return {
            **self.snapshot(),
            "result_seq": self.result_sequence,
            "worker_seq": self._decisions.latest,
            "goal_seq": self._turns.goal[0],
            "prompt_seq": self._turns.prompt_seq,
            "tool_history_checkpoint": self._tools.checkpoint(),
        }

    def restore(self, checkpoint: WorkerHookCheckpoint) -> None:
        """Restore the most recent report and decision before admitting new hooks."""
        require_checkpoint_order(checkpoint)
        self._started = checkpoint["session_started"]
        self._turns.restore(
            (checkpoint["result_seq"], checkpoint["last_assistant_message"] or ""),
            (checkpoint["goal_seq"], checkpoint["goal"] or ""),
            checkpoint["prompt_seq"],
        )
        self._gaps.restore(checkpoint["gaps"])
        self._last_event_at = checkpoint["last_event_at"]
        self._tools.restore(checkpoint["tool_history_checkpoint"])
        self._decisions.restore(checkpoint)

    def inputs_since(self, baseline: int) -> list[tuple[int, str]]:
        """Retain intermediate receipts even when a newer input arrives."""
        return self._input.since(baseline)

    def snapshot(self) -> HookContextSnapshot:
        """Project the newest goals, files, results, and still-open failure."""
        files, results = self._tools.files_and_results()
        return {
            "session_started": self._started,
            "goal": self._turns.goal[1] or None,
            "active_files": files,
            "in_flight_tool": self._tools.in_flight(
                max(self._decisions.prompt_epoch, self._turns.prompt_seq)
            ),
            "last_results": results,
            "open_failure": self._tools.open_failure(),
            "last_assistant_message": self._turns.assistant[1] or None,
            "gaps": self._gaps.report(),
            "pending_decision": self._decisions.pending(),
            "prompt_epoch": self._decisions.prompt_epoch,
            "turn_seq": max(self._turns.prompt_seq, self._tools.newest()),
            "last_event_at": self._last_event_at,
        }
