"""A durable worker record read back from disk, checked before it is admitted."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from punt_vox.daemon.workers.model import WorkerRecord

if TYPE_CHECKING:
    from punt_vox.daemon.workers.types import WorkerPayload

__all__ = ["stored_worker_record"]

# The fields a record stores; a listing adds more to the payload. Spelled out
# because postponed annotations hide ``NotRequired`` from ``__required_keys__``.
_STORED_KEYS = frozenset(WorkerRecord.__dataclass_fields__)


def stored_worker_record(data: object) -> WorkerRecord:
    """Narrow untrusted JSON into an immutable worker record.

    Raises:
        ValueError: If *data* is not a complete worker record.
    """
    if not isinstance(data, dict):
        raise ValueError("Invalid worker record")
    fields = cast("dict[str, object]", data)
    if (
        not all(
            isinstance(fields.get(key), str) for key in _STORED_KEYS - {"last_report"}
        )
        or fields.get("state") not in ("starting", "ready", "exited", "stopped")
        or not isinstance(fields.get("last_report"), dict)
    ):
        raise ValueError("Invalid worker record")
    stored = cast("WorkerPayload", fields)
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
