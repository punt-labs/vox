"""Restore durable worker hook projections before the daemon accepts hooks."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, cast, final

if TYPE_CHECKING:
    from punt_vox.daemon.hook_sessions import HookContextStore
    from punt_vox.daemon.hook_snapshot import WorkerHookCheckpoint
    from punt_vox.daemon.workers.model import WorkerRecord

logger = logging.getLogger(__name__)


@final
class WorkerRecovery:
    """Use durable records without replaying hooks or performing harness cleanup."""

    __slots__ = ("_store",)
    _store: HookContextStore

    def __new__(cls, store: HookContextStore) -> Self:
        """Restore checkpoints into *store*."""
        self = super().__new__(cls)
        self._store = store
        return self

    def restore(self, records: list[WorkerRecord]) -> None:
        """Restore each supported active checkpoint in isolation."""
        for record in records:
            if record.state not in ("starting", "ready"):
                continue
            try:
                checkpoint = self.checkpoint(record)
                if checkpoint is not None:
                    self._store.restore(record.id, checkpoint)
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning(
                    "Worker %s hook checkpoint unavailable (%s)",
                    record.id,
                    self.reason(exc),
                )

    @staticmethod
    def reason(exc: Exception) -> str:
        """Name the failure by type, and the missing field for a KeyError."""
        if isinstance(exc, KeyError) and exc.args:
            return f"KeyError: missing {exc.args[0]!r}"
        return type(exc).__name__

    @staticmethod
    def checkpoint(record: WorkerRecord) -> WorkerHookCheckpoint | None:
        """Find the durable projection, refusing results with no ordering metadata."""
        if "worker_seq" in record.last_report:
            return cast("WorkerHookCheckpoint", record.last_report)
        if record.last_report.get("last_assistant_message"):
            raise ValueError("Worker result has no checkpoint ordering")
        return None
