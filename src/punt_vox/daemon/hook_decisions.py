"""Ordered decision state and bounded acknowledgements of dialog answers."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.hook_context_projection import HookText
from punt_vox.daemon.hook_decision_types import PendingDecision

if TYPE_CHECKING:
    from punt_vox.daemon.hook_snapshot import WorkerHookCheckpoint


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
