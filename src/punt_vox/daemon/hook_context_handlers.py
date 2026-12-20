"""WebSocket endpoints for hook ingestion and curated session context."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Self, cast, final

from punt_vox.daemon._parse import parse_required_str
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from collections.abc import Mapping

    from starlette.websockets import WebSocket

    from punt_vox.daemon.hook_context_types import HookIngest
    from punt_vox.daemon.types import MessageHandler


class _ContextStore(Protocol):
    """The two store operations the RPCs use, so this layer names no store class."""

    # PY-TS-14: the JSON wire payload is validated and redacted by the store.
    def ingest(self, payload: dict[str, object]) -> None:
        """Fold one unmanaged hook envelope into its session's context."""
        ...

    def snapshot(self, session: str) -> Mapping[str, object]:
        """Return a session's curated context, or raise LookupError."""
        ...


@final
class HookContextHandlers:
    """Bind the two RPCs to the same daemon-owned context store."""

    __slots__ = ("_ingest", "_store")
    _store: _ContextStore
    _ingest: HookIngest | None  # PY-TS-14: standalone stores have no worker actor.

    def __new__(
        cls,
        store: _ContextStore,
        ingest: HookIngest | None = None,  # PY-TS-14: absent uses unmanaged ingestion.
    ) -> Self:
        """Bind the RPCs to the daemon's context store."""
        self = super().__new__(cls)
        self._store = store
        self._ingest = ingest
        return self

    def handlers(self) -> dict[str, MessageHandler]:
        """Expose the RPC dispatch entries."""
        return {"hook_event": self.ingest, "hook_context": self.snapshot}

    async def ingest(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Accept exactly one live event; never accept a ledger or snapshot."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        payload = msg.get("payload")
        if not isinstance(payload, dict):
            await reply.error("hook_event requires one hook payload object")
            return
        try:
            worker_only = msg.get("worker_only", False)
            if not isinstance(worker_only, bool):
                raise ValueError("worker_only must be boolean")
            event = cast("dict[str, object]", payload)
            if self._ingest is not None:
                await self._ingest(event, worker_only=worker_only)
            elif worker_only:
                raise ValueError("Worker admission is unavailable")
            else:
                self._store.ingest(event)
        except RecursionError:
            await reply.error("hook payload nesting exceeds the limit")
            return
        except (ValueError, OSError, RuntimeError) as exc:
            await reply.error(exc)
            return
        await reply.send({"type": "hook_event_accepted"})

    async def snapshot(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Return a snapshot for just the requested hook session."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            snapshot = self._store.snapshot(parse_required_str(msg, "session_id"))
        except (ValueError, LookupError) as exc:
            await reply.error(exc)
            return
        await reply.send({"type": "hook_context", "snapshot": snapshot})
