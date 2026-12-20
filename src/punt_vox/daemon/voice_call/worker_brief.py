"""Spoken-call views of a worker: short enough to read aloud and to seed a prompt."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, final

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

    __slots__ = ()

    @staticmethod
    def summary(worker: WorkerPayload) -> dict[str, object]:
        """Return the identity, task, spoken state and lifecycle, for lists.

        ``state`` is the spoken word (working, blocked, idle, finished);
        ``lifecycle`` is the registry's launch phase.
        """
        return {
            "worker_id": worker["id"],
            "task": WorkerBrief._clip(worker["task"]),
            "project": worker["project"],
            "state": WorkerActivity(worker).state,
            "lifecycle": worker["state"],
            "decision_choices": WorkerActivity(worker).decision_choices,
        }

    @staticmethod
    def snapshot(
        worker: WorkerPayload, fields: tuple[str, ...] = _REPORT_FIELDS
    ) -> dict[str, object]:
        """Return the summary plus the worker's latest curated progress."""
        report = worker["last_report"]
        progress = {
            field: WorkerBrief._clip(value) if isinstance(value, str) else value
            for field in fields
            if (value := report.get(field)) is not None
        }
        return {
            **WorkerBrief.summary(worker),
            "branch": worker["branch"],
            "progress": progress,
        }

    @staticmethod
    def detail(worker: WorkerPayload, now: float) -> dict[str, object]:
        """Return the snapshot plus what the worker is doing as of ``now``."""
        return {
            **WorkerBrief.snapshot(worker, _STATUS_FIELDS),
            "activity": WorkerActivity(worker).detail(now),
        }

    @staticmethod
    def _clip(text: str) -> str:
        return text if len(text) <= _CLIP else text[: _CLIP - 1] + "…"
