"""Worker JSON conversion is confined to disk and RPC boundaries."""

from __future__ import annotations

from copy import deepcopy
from typing import cast, final

from punt_vox.voxd.workers.model import WorkerRecord
from punt_vox.voxd.workers.types import RetireReport, StoredWorker, WorkerPayload

__all__ = ["WorkerPayload", "WorkerRecordCodec"]


@final
class WorkerRecordCodec:
    """Narrow untrusted JSON into an immutable, typed domain checkpoint."""

    __slots__ = ()

    @classmethod
    def public(cls, record: WorkerRecord) -> WorkerPayload:
        """Expose report excerpts without the internal tool history checkpoint."""
        payload = cls.encode(record)
        payload["last_report"].pop("tool_history_checkpoint", None)
        return payload

    @staticmethod
    def retired(record: WorkerRecord) -> RetireReport:
        """Name each thing a completed retire removed."""
        return {
            "id": record.id,
            "steps": [
                f"worktree removed: {record.worktree}",
                f"branch deleted: {record.branch}",
                "registry record cleared",
            ],
        }

    @staticmethod
    def encode(record: WorkerRecord) -> WorkerPayload:
        """Expose JSON-compatible data only when crossing a serialization edge."""
        return {
            "id": record.id,
            "provider": record.provider,
            "harness": record.harness,
            "session": record.session,
            "project": record.project,
            "worktree": record.worktree,
            "branch": record.branch,
            "task": record.task,
            "state": record.state,
            "created_at": record.created_at,
            "last_report": deepcopy(dict(record.last_report)),
        }

    @staticmethod
    def decode(data: object) -> WorkerRecord:
        """Validate all common fields before admitting a durable worker record."""
        if not isinstance(data, dict):
            raise ValueError("Invalid worker record")
        fields = cast("dict[str, object]", data)
        if (
            not all(
                isinstance(fields.get(key), str)
                for key in StoredWorker.__required_keys__ - {"last_report"}
            )
            or fields.get("state") not in ("starting", "ready", "exited", "stopped")
            or not isinstance(fields.get("last_report"), dict)
        ):
            raise ValueError("Invalid worker record")
        payload = {key: fields[key] for key in StoredWorker.__required_keys__}
        return WorkerRecord(**cast("StoredWorker", payload))
