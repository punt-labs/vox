"""The boss prompt: its role, the repositories it may use, and the live workers."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.voxd.voice_call.call_clock import CallClock
from punt_vox.voxd.voice_call.seed_text import SeedText
from punt_vox.voxd.voice_call.worker_brief import WorkerBrief

if TYPE_CHECKING:
    from datetime import datetime

    from punt_vox.voxd.voice_call.brief import CallBrief
    from punt_vox.voxd.workers.types import WorkerPayload

__all__ = ["CallSeed"]


@final
class CallSeed:
    """Render the prompt, capped so it never crowds out the conversation."""

    __slots__ = ("_brief", "_clock", "_projects", "_workers")
    _projects: tuple[str, ...]
    _workers: list[WorkerPayload]
    _clock: CallClock
    _brief: CallBrief | None  # None: an unbriefed call, delegating as always.
    LIMIT: Final = 10_000  # bytes, UTF-8: the role, clock, repositories and workers
    # The base budget plus the clarification and the largest brief the session
    # may send, so a legitimate brief is never refused for a busy worker list.
    TOTAL_LIMIT: Final = 15_000

    def __new__(
        cls,
        projects: tuple[str, ...],
        workers: list[WorkerPayload],
        *,
        now: datetime | None = None,  # None reads the host clock.
        brief: CallBrief | None = None,
    ) -> Self:
        """Bind the allowlisted repositories, the registry snapshot and the clock."""
        self = super().__new__(cls)
        self._brief = brief
        self._clock = CallClock(now)
        self._projects = projects
        self._workers = sorted(workers, key=lambda w: w["created_at"], reverse=True)
        return self

    @staticmethod
    def baseline() -> str:
        """Return the stable role alone: the agent's own prompt before any call."""
        return SeedText.ROLE

    def prompt(self, labels: dict[str, str] | None = None) -> str:
        """Return the prompt, dropping the oldest workers until it fits LIMIT.

        The brief and its clarification are added to that budget, never taken
        from it, and are never trimmed.

        Raises:
            ValueError: When the prompt with the brief exceeds TOTAL_LIMIT.
        """
        text = self._fitted(labels or {}, SeedText.notes(self._brief))
        size = len(text.encode())
        if size > self.TOTAL_LIMIT:
            raise ValueError(
                f"the call prompt is {size} bytes with the brief; "
                f"the limit is {self.TOTAL_LIMIT}"
            )
        return text

    def _fitted(self, labels: dict[str, str], notes: str) -> str:
        """Render, dropping the oldest workers until the base fits LIMIT."""
        budget = self.LIMIT + len(notes.encode())
        briefs = [WorkerBrief.snapshot(worker) for worker in self._workers]
        if len(self._render([], labels, notes).encode()) > budget:
            labels = {}
        text = self._render(briefs, labels, notes)
        while len(text.encode()) > budget and briefs:
            briefs.pop()
            text = self._render(briefs, labels, notes)
        return text.encode()[:budget].decode(errors="ignore")

    def _render(
        self, briefs: list[dict[str, object]], labels: dict[str, str], notes: str
    ) -> str:
        projects = json.dumps(list(self._projects), ensure_ascii=False)
        lines = [
            SeedText.ROLE,
            *([notes] if notes else []),
            self._clock.line(),
            f"Repositories a worker may use: {projects}",
        ]
        if len(self._projects) == 1:
            lines.append("start_worker uses that repository when no project is given.")
        if not self._projects:
            lines.append(SeedText.NO_REPOS)
        if labels:
            lines.append(
                "Spoken worker labels to worker IDs (JSON): "
                + json.dumps(labels, ensure_ascii=False, separators=(",", ":"))
            )
        state = {
            "workers": briefs,
            "older_workers_omitted": len(self._workers) - len(briefs),
        }
        lines.append(
            "Workers right now, newest first (JSON): "
            + json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        )
        return "\n".join(lines)
