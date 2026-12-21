"""Spoken-call views of a worker: short enough to read aloud and to seed a prompt."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.voice_call.worker_activity import WorkerActivity

if TYPE_CHECKING:
    from punt_vox.daemon.workers.types import WorkerPayload

__all__ = ["WorkerBrief"]

# The fields of a hook snapshot a person asks about; the rest is bookkeeping.
_REPORT_FIELDS: Final = (
    "goal",
    "last_assistant_message",
    "open_failure",
    "pending_decision",
)
# A status says the open failure once, under its activity.
_STATUS_FIELDS: Final = tuple(f for f in _REPORT_FIELDS if f != "open_failure")
_CLIP: Final = 400


@final
class WorkerBrief:
    """Project a worker payload to what the voice agent needs to speak about it."""

    __slots__ = ("_worker",)
    _worker: WorkerPayload

    def __new__(cls, worker: WorkerPayload) -> Self:
        """Brief *worker*."""
        self = super().__new__(cls)
        self._worker = worker
        return self

    def summary(self) -> dict[str, object]:
        """Return the identity, task, spoken state and lifecycle, for lists.

        ``state`` is the spoken word (working, blocked, idle, finished);
        ``lifecycle`` is the registry's launch phase.
        """
        worker = self._worker
        activity = WorkerActivity(worker)
        return {
            "worker_id": worker["id"],
            "task": self._clip(worker["task"]),
            "project": worker["project"],
            "state": activity.state,
            "lifecycle": worker["state"],
            "decision_choices": activity.decision_choices,
        }

    def snapshot(self, fields: tuple[str, ...] = _REPORT_FIELDS) -> dict[str, object]:
        """Return the summary plus the worker's latest curated progress."""
        report = self._worker["last_report"]
        progress = {
            field: self._clip(value) if isinstance(value, str) else value
            for field in fields
            if (value := report.get(field)) is not None
        }
        return {
            **self.summary(),
            "branch": self._worker["branch"],
            "progress": progress,
        }

    def detail(self, now: float) -> dict[str, object]:
        """Return the snapshot plus what the worker is doing as of ``now``."""
        return {
            **self.snapshot(_STATUS_FIELDS),
            "activity": WorkerActivity(self._worker).detail(now),
        }

    @staticmethod
    def _clip(text: str) -> str:
        return text if len(text) <= _CLIP else text[: _CLIP - 1] + "…"
