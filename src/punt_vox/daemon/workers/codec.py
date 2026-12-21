"""Worker JSON conversion is confined to disk and RPC boundaries."""

from __future__ import annotations

from typing import cast, final

from punt_vox.daemon.workers.model import WorkerRecord
from punt_vox.daemon.workers.types import RetireReport, WorkerPayload

__all__ = ["WorkerPayload", "WorkerRecordCodec"]

# The fields a record stores; a listing adds more to the payload. Spelled out
# because postponed annotations hide ``NotRequired`` from ``__required_keys__``.
_STORED_KEYS = frozenset(WorkerRecord.__dataclass_fields__)


@final
class WorkerRecordCodec:
    """Narrow untrusted JSON into an immutable, typed domain checkpoint."""

    __slots__ = ()

    @classmethod
    def public(cls, record: WorkerRecord) -> WorkerPayload:
        """Expose report excerpts without the internal tool history checkpoint."""
        payload = record.payload()
        payload["last_report"].pop("tool_history_checkpoint", None)
        return payload

    @staticmethod
    def retired(record: WorkerRecord) -> RetireReport:
        """Name what a completed retire did, as the discard recorded it."""
        steps = cast("list[object]", record.last_report.get("discard_steps", []))
        done = [str(step) for step in steps]
        return {"id": record.id, "steps": [*done, "registry record cleared"]}

    @staticmethod
    def decode(data: object) -> WorkerRecord:
        """Validate all common fields before admitting a durable worker record."""
        if not isinstance(data, dict):
            raise ValueError("Invalid worker record")
        fields = cast("dict[str, object]", data)
        if (
            not all(
                isinstance(fields.get(key), str)
                for key in _STORED_KEYS - {"last_report"}
            )
            or fields.get("state") not in ("starting", "ready", "exited", "stopped")
            or not isinstance(fields.get("last_report"), dict)
        ):
            raise ValueError("Invalid worker record")
        stored = cast(
            "WorkerPayload",
            {key: fields[key] for key in _STORED_KEYS},
        )
        return WorkerRecord(
            id=stored["id"],
            provider=stored["provider"],
            harness=stored["harness"],
            session=stored["session"],
            project=stored["project"],
            worktree=stored["worktree"],
            branch=stored["branch"],
            task=stored["task"],
            state=stored["state"],
            created_at=stored["created_at"],
            last_report=stored["last_report"],
        )
