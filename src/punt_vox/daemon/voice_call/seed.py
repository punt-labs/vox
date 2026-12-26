"""The boss prompt: its role, the repositories it may use, and the live workers."""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Final, Self, final
from zoneinfo import ZoneInfo

from punt_vox.daemon.voice_agent.host_zone import HostZone
from punt_vox.daemon.voice_call.prompt_notes import PromptNotes
from punt_vox.daemon.voice_call.seed_text import SeedText
from punt_vox.daemon.voice_call.worker_brief import WorkerBrief

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.session_block import SessionBlock
    from punt_vox.daemon.workers.types import WorkerPayload

__all__ = ["CallSeed"]


@final
class CallSeed:
    """Render the prompt, capped so it never crowds out the conversation."""

    __slots__ = ("_clock", "_notes", "_projects", "_workers")
    _projects: tuple[str, ...]
    _workers: list[WorkerPayload]
    _clock: str  # One sentence: when the call started, in the host's zone.
    _notes: PromptNotes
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
        session: SessionBlock | None = None,
    ) -> Self:
        """Bind the allowlisted repositories, the registry snapshot and the clock."""
        self = super().__new__(cls)
        self._notes = PromptNotes(brief, session)
        self._clock = self._clock_line(
            datetime.now(ZoneInfo(HostZone().name())) if now is None else now
        )
        self._projects = projects
        self._workers = sorted(workers, key=lambda w: w["created_at"], reverse=True)
        return self

    @staticmethod
    def _clock_line(now: datetime) -> str:
        """Name the weekday, date, time, zone and UTC offset of ``now``.

        The agent's own timezone setting is a provision-time guess that goes stale
        when the host travels, so each call states the time itself.
        """
        zone = now.tzinfo.key if isinstance(now.tzinfo, ZoneInfo) else "UTC"
        offset = now.utcoffset()
        minutes = 0 if offset is None else int(offset.total_seconds() // 60)
        sign = "+" if minutes >= 0 else "-"
        hours, rest = divmod(abs(minutes), 60)
        return (
            f"At the start of this call it is {now:%A %Y-%m-%d %H:%M} "
            f"({zone}, UTC{sign}{hours:02d}:{rest:02d})."
        )

    @staticmethod
    def baseline() -> str:
        """Return the stable role alone: the agent's own prompt before any call."""
        return SeedText.ROLE

    def prompt(self, labels: dict[str, str] | None = None) -> str:
        """Return the prompt, dropping the oldest workers until it fits LIMIT.

        The brief, its clarification and the session block are added to that
        budget, never taken from it, and are never trimmed. The block has its
        own budget on top of TOTAL_LIMIT, as is the session persona's excess.

        Raises:
            ValueError: When the prompt with the brief exceeds TOTAL_LIMIT.
        """
        text = self._fitted(labels or {}, self._notes.text())
        size = len(text.encode())
        limit = self._notes.cap(self.TOTAL_LIMIT)
        if size > limit:
            raise ValueError(
                f"the call prompt is {size} bytes with the brief and the session "
                f"block; the limit is {limit}"
            )
        return text

    def _fitted(self, labels: dict[str, str], notes: str) -> str:
        """Render, dropping the oldest workers until the base fits LIMIT."""
        # The session persona is longer than the fresh one; the base budget is
        # for the workers, so the difference is not taken from them.
        budget = self._notes.budget(self.LIMIT)
        briefs = [WorkerBrief(worker).snapshot() for worker in self._workers]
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
            self._notes.role(),
            *([notes] if notes else []),
            self._clock,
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
