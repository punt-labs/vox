"""Spoken-call views of a worker: short enough to read aloud and to seed a prompt."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Literal, Self, cast, final

if TYPE_CHECKING:
    from punt_vox.daemon.workers.types import WorkerPayload

__all__ = ["ActivityState", "WorkerActivity", "WorkerBrief"]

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
# Report keys set when launch, stop or cleanup failed: nothing more will happen.
_ERROR_KEYS: Final = ("launch_error", "stop_error", "cleanup_error")

# The state words the voice agent speaks; the registry's launch phase is not one.
type ActivityState = Literal["working", "blocked", "idle", "finished"]


@final
class WorkerActivity:
    """Read one worker's hook-derived state, tool, files and failure.

    Every field comes from the report voxd checkpoints as hook events arrive,
    so nothing here reads the worker's terminal.
    """

    __slots__ = ("_lifecycle", "_report")
    _lifecycle: str
    _report: dict[str, object]  # PY-TS-14: extensible harness JSON at the edge.

    def __new__(cls, worker: WorkerPayload) -> Self:
        """Bind the worker's launch phase and its latest hook report."""
        self = super().__new__(cls)
        self._lifecycle = worker["state"]
        self._report = worker["last_report"]
        return self

    @property
    def state(self) -> ActivityState:
        """Return blocked on a permission question, finished once a turn has ended.

        A Stop ends the turn; the word stays ``finished`` until a new prompt or
        tool starts, whatever lifecycle events follow.
        """
        if self._gone:
            return "finished"
        pending = self._report.get("pending_decision")
        if isinstance(pending, dict):
            return self._asked(cast("dict[str, object]", pending))
        if self._report.get("in_flight_tool"):
            return "working"
        if not self._count("worker_seq"):
            return "idle"
        return "finished" if self._turn_ended() else "working"

    @property
    def _gone(self) -> bool:
        """Return whether the worker has exited, stopped or failed to launch or stop."""
        return self._lifecycle in ("exited", "stopped") or any(
            key in self._report for key in _ERROR_KEYS
        )

    def _asked(self, pending: dict[str, object]) -> ActivityState:
        """Return the word for an open question: blocked, or waiting for a prompt."""
        if pending.get("notification_type") != "idle_prompt":
            return "blocked"
        return "finished" if self._count("turn_seq") else "idle"

    def _turn_ended(self) -> bool:
        """Return whether no prompt or tool began after the last Stop or question."""
        ended = self._count("prompt_epoch")
        return bool(ended) and self._count("turn_seq") <= ended

    def _count(self, field: str) -> int:
        """Return a sequence field of the report, 0 when absent or not a number."""
        value = self._report.get(field, 0)
        return value if isinstance(value, int) else 0

    @property
    def decision_choices(self) -> list[str]:
        """Return the answers the person may give to a pending permission prompt."""
        pending = self._report.get("pending_decision")
        if (
            isinstance(pending, dict)
            and cast("dict[str, object]", pending).get("notification_type")
            == "permission_prompt"
        ):
            return ["approve", "deny"]
        return []

    def detail(self, now: float) -> dict[str, object]:
        """Return the tool, files, open failure and silence, omitting what is unseen."""
        detail: dict[str, object] = {"files": self._files()}
        # Termination keeps the last hook report, so a gone worker runs no tool.
        if (tool := self._report.get("in_flight_tool")) and not self._gone:
            detail["tool_in_flight"] = tool
        if isinstance(failure := self._report.get("open_failure"), dict):
            found = cast("dict[str, object]", failure)
            detail["open_failure"] = {
                "tool": found.get("tool", ""),
                "result": found.get("result", ""),
            }
        heard = self._report.get("last_event_at")
        if isinstance(heard, int | float) and 0 < heard <= now:
            detail["seconds_since_last_event"] = int(now - heard)
        return detail

    def _files(self) -> list[str]:
        """Return the paths the worker has touched, dropping any that is not text."""
        files = self._report.get("active_files")
        if not isinstance(files, list):
            return []
        return [f for f in cast("list[object]", files) if isinstance(f, str)]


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
