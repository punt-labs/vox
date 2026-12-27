"""Admit managed hooks promptly and serialize their durable progress checkpoints."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from typing import TYPE_CHECKING, Self, cast, final

from punt_vox.core.hook_context_projection import HookText
from punt_vox.daemon.hook_gaps import HookGaps
from punt_vox.daemon.voice_call.progress_types import WorkerProgress
from punt_vox.daemon.wire_reply import WireReply
from punt_vox.daemon.workers.recovery import WorkerRecovery
from punt_vox.daemon.workers.registry import WorkerRegistry

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.daemon.hook_decision_types import PendingDecision
    from punt_vox.daemon.hook_sessions import HookContextStore
    from punt_vox.daemon.voice_call.progress import ProgressEvents
    from punt_vox.daemon.workers.model import WorkerRecord

__all__ = ["HookReports", "WorkerHooks"]


@final
class HookReports:
    """Track only successfully checkpointed sequences in a bounded session window."""

    __slots__ = ("_sessions",)
    _sessions: OrderedDict[str, HookGaps]

    def __new__(cls) -> Self:
        """Create an empty delivery window matching the context store's capacity."""
        self = super().__new__(cls)
        self._sessions = OrderedDict()
        return self

    def observe(
        self,
        session: str,
        payload: dict[str, object],
        pending: PendingDecision | None,
        *,
        latest: int,
    ) -> WorkerProgress | None:
        """Project a validated event only after its checkpoint succeeded."""
        history = self._sessions.setdefault(session, HookGaps())
        self._sessions.move_to_end(session)
        if len(self._sessions) > 64:
            self._sessions.popitem(last=False)
        seq = cast("int", payload["relay_seq"])
        if not history.observe(seq):
            return None
        if payload.get("hook_event_name") == "Stop" and seq < latest:
            return None
        return self._event(session, seq, payload, pending)

    @staticmethod
    def _event(
        session: str,
        seq: int,
        payload: dict[str, object],
        pending: PendingDecision | None,
    ) -> WorkerProgress | None:
        if payload.get("hook_event_name") == "Stop":
            return WorkerProgress(
                session,
                seq,
                "finished",
                HookText(payload.get("last_assistant_message")).clip(),
            )
        if (
            payload.get("hook_event_name") == "Notification"
            and pending is not None
            and pending["seq"] == seq
        ):
            return WorkerProgress(
                session,
                seq,
                "needs_decision",
                pending["message"],
                pending["notification_type"],
            )
        return None


@final
class WorkerHooks:
    """Keep admission responsive while lifecycle and checkpoints share an actor."""

    __slots__ = ("_events", "_lock", "_registry", "_reports", "_store")
    _reports: HookReports
    _events: ProgressEvents | None  # None drops events when no call stream is wired.
    _store: HookContextStore
    _registry: WorkerRegistry
    _lock: asyncio.Lock

    def __new__(
        cls,
        store: HookContextStore,
        registry: WorkerRegistry,
        lock: asyncio.Lock,
        events: ProgressEvents | None = None,  # None omits call subscribers.
    ) -> Self:
        """Bind the same store and actor used by worker RPCs."""
        self = super().__new__(cls)
        self._store, self._registry, self._lock = store, registry, lock
        self._reports = HookReports()
        self._events = events
        return self

    async def admit(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Check advisory metadata without waiting behind worker launches."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            admitted, retryable = await asyncio.to_thread(
                self._registry.hook_records.admission,
                msg.get("session_id"),
                msg.get("cwd"),
                msg.get("hook_event_name"),
            )
        except (OSError, ValueError, RuntimeError) as exc:
            await reply.error(exc)
            return
        await reply.send(
            {
                "type": "worker_hook_admission",
                "admitted": admitted,
                "retryable": retryable,
            }
        )

    async def ingest(self, payload: dict[str, object], *, worker_only: bool) -> None:
        """Revalidate admission and checkpoint before returning a delivery receipt."""
        if not worker_only and await asyncio.to_thread(self._target, payload) is None:
            self._store.ingest(payload)
            return
        async with self._lock:
            event = await asyncio.to_thread(
                self._ingest, payload, worker_only=worker_only
            )
            if event is not None and self._events is not None:
                self._events.publish(event)

    def _ingest(
        self, payload: dict[str, object], *, worker_only: bool
    ) -> WorkerProgress | None:
        record = self._target(payload)
        if record is None:
            if not worker_only:
                self._store.ingest(payload)
            return None
        sequence = payload.get("relay_seq")
        if type(sequence) is int and self._registry.hook_records.acknowledged(
            record, sequence
        ):
            return None
        self._project(record, payload)
        snapshot = self._store.snapshot(record.id)
        return self._reports.observe(
            record.id,
            payload,
            snapshot["pending_decision"],
            latest=self._store.worker_sequence(record.id),
        )

    def _target(self, msg: dict[str, object]) -> WorkerRecord | None:
        return self._registry.hook_records.match(
            msg.get("session_id"), msg.get("cwd"), msg.get("hook_event_name")
        )

    def _project(self, record: WorkerRecord, payload: dict[str, object]) -> None:
        exited = self._registry.hook_records.exited(record)
        if exited:
            self._restore_exit(record)
        try:
            self._store.ingest_worker(payload)
            if exited:
                checkpoint = self._store.checkpoint(record.id)
                if checkpoint is not None:
                    self._registry.checkpoint_exit(record, checkpoint)
            else:
                self._registry.checkpoint_progress(record)
        finally:
            if exited:
                self._store.release_worker(record.id)

    def _restore_exit(self, record: WorkerRecord) -> None:
        try:
            self._store.restore(record.id, WorkerRecovery.checkpoint(record))
        except (KeyError, TypeError, ValueError):
            raise ValueError("Saved worker hook checkpoint is unavailable") from None
