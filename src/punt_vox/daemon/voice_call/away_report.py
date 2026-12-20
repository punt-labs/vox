"""What happened while the person was away: results and open worker questions."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Self, cast, final

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.departure_cursor import DepartureCursor
    from punt_vox.daemon.workers.types import WorkerPayload

__all__ = ["AwayReport"]


@final
class AwayReport:
    """Say what each worker did since the cursor last saw it."""

    __slots__ = ("_cursor",)
    _cursor: DepartureCursor

    def __new__(cls, cursor: DepartureCursor) -> Self:
        """Bind the durable departure state the report is measured from."""
        self = super().__new__(cls)
        self._cursor = cursor
        return self

    def report(self, workers: list[WorkerPayload]) -> tuple[str, dict[str, str]]:
        """Name the most recent away results and the current worker questions."""
        baseline = ((w["id"], self.sequence(w, "result_seq")) for w in workers)
        if not self._cursor.load(baseline):
            return "", {}
        updates: list[tuple[str, str, str]] = []
        for worker in sorted(workers, key=lambda row: row["created_at"], reverse=True):
            worker_id = worker["id"]
            update, result = self._update(worker, self._cursor.sequence(worker_id))
            if update:
                project = Path(worker["project"]).name or "the project"
                updates.append((worker_id, project, update))
            self._cursor.record(worker_id, result)
        return self._labelled_updates(updates)

    @staticmethod
    def _labelled_updates(
        updates: list[tuple[str, str, str]],
    ) -> tuple[str, dict[str, str]]:
        counts = Counter(project.casefold() for _, project, _ in updates)
        ordinals: Counter[str] = Counter()
        labels: dict[str, str] = {}
        spoken: list[str] = []
        for worker_id, project, update in updates:
            key = project.casefold()
            if counts[key] == 1:
                label = f"The worker in {project}"
            else:
                ordinals[key] += 1
                label = f"Worker {ordinals[key]} in {project}"
            labels[label] = worker_id
            spoken.append(f"{label} {update}")
        if not spoken:
            return "", labels
        opening = " ".join(spoken)
        return f"While you were away, {opening[:1].lower()}{opening[1:]}", labels

    @classmethod
    def _update(cls, worker: WorkerPayload, prior: int) -> tuple[str, int]:
        snippets: list[str] = []
        result = worker["last_report"].get("last_assistant_message")
        sequence = cls.sequence(worker, "result_seq")
        if sequence > prior and isinstance(result, str):
            snippets.append(f"finished: {cls._speech(result)}")
        else:
            sequence = 0
        if question := cls._pending_question(worker):
            subject = "It " if snippets else ""
            snippets.append(f"{subject}needs your input: {cls._speech(question)}")
        return " ".join(snippets), sequence

    @staticmethod
    def _pending_question(worker: WorkerPayload) -> str:
        pending = worker["last_report"].get("pending_decision")
        if worker["state"] not in ("starting", "ready") or not isinstance(
            pending, dict
        ):
            return ""
        message = cast("dict[str, object]", pending).get("message")
        return message if isinstance(message, str) else ""

    @staticmethod
    def _speech(text: str) -> str:
        spoken = " ".join(text.split())
        if len(spoken) > 160:
            return spoken[:159] + "…"
        return spoken if spoken.endswith((".", "?", "!", "…")) else spoken + "."

    @staticmethod
    def sequence(worker: WorkerPayload, field: str) -> int:
        """Return the integer ``field`` of the worker's last report, else 0."""
        value = worker["last_report"].get(field)
        return int(value) if isinstance(value, int) else 0
