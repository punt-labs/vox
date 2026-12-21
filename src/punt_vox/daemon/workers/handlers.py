"""Worker RPCs are thin adapters over the daemon-owned registry."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.daemon._parse import WireMessage
from punt_vox.daemon.hook_context_handlers import HookContextHandlers
from punt_vox.daemon.wire_reply import WireReply
from punt_vox.daemon.workers.actor import WorkerActor
from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.start_request import WorkerStart

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.websockets import WebSocket

    from punt_vox.daemon.hook_sessions import HookContextStore
    from punt_vox.daemon.types import MessageHandler
    from punt_vox.daemon.voice_call.progress import ProgressEvents
    from punt_vox.daemon.workers.registry import WorkerRegistry
    from punt_vox.daemon.workers.types import RetireReport, WorkerPayload


@final
class WorkerHandlers:
    """Adapt worker wire RPCs and hook ingestion onto one serialized actor."""

    __slots__ = ("_actor",)
    _actor: WorkerActor
    ROUTES: ClassVar[tuple[str, ...]] = (
        "worker_start",
        "worker_list",
        "worker_stop",
        "worker_retire",
        "worker_steer",
    )

    def __new__(cls, actor: WorkerActor) -> Self:
        """Bind the actor every worker RPC is serialized through."""
        self = super().__new__(cls)
        self._actor = actor
        return self

    @classmethod
    def build(
        cls,
        registry: WorkerRegistry,
        store: HookContextStore | None = None,  # PY-TS-14: absent omits hook RPCs.
    ) -> dict[str, MessageHandler]:
        """Construct one serialized actor and expose its worker control surface."""
        return cls(WorkerActor(registry, store)).handlers(store)

    def handlers(
        self,
        store: HookContextStore | None = None,  # PY-TS-14: absent omits hook RPCs.
        events: ProgressEvents | None = None,  # None omits live report subscribers.
    ) -> dict[str, MessageHandler]:
        """Expose the worker RPCs, plus hook ingestion when a store exists."""
        result: dict[str, MessageHandler] = dict.fromkeys(self.ROUTES, self.handle)
        if store is not None:
            hooks = self._actor.hooks(store, events)
            result.update(HookContextHandlers(store, hooks.ingest).handlers())
            result["worker_hook_admission"] = hooks.admit
        return result

    async def _start(self, msg: dict[str, object]) -> WorkerPayload:
        return await self._actor.start(
            WorkerStart(
                WireMessage(msg).required_str("task"),
                WireMessage(msg).required_str("project"),
                provider=str(msg.get("provider", "tmux")),
                harness=str(msg.get("harness", "claude")),
            )
        )

    async def _stop(self, msg: dict[str, object]) -> WorkerPayload:
        return await self._actor.stop(WireMessage(msg).required_str("worker_id"))

    async def _retire(self, msg: dict[str, object]) -> RetireReport:
        mode = DiscardMode.FORCE if msg.get("force") is True else DiscardMode.RETIRE
        return await self._actor.retire(
            WireMessage(msg).required_str("worker_id"), mode=mode
        )

    async def _list(self, _msg: dict[str, object]) -> list[WorkerPayload]:
        return await self._actor.workers()

    async def _dispatch(self, msg: dict[str, object]) -> object:
        operations: dict[str, Callable[[dict[str, object]], Awaitable[object]]] = {
            "worker_start": self._start,
            "worker_stop": self._stop,
            "worker_retire": self._retire,
            "worker_list": self._list,
            "worker_steer": self._actor.steer_request,
        }
        operation = operations.get(str(msg["type"]))
        if operation is None:
            raise ValueError("Unknown worker RPC")
        return await operation(msg)

    async def handle(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Reply with the result, a rejection, or a path-free fault.

        A daemon-side failure -- the policy file unreadable, not UTF-8, or
        without a closing fence -- is a fault: the wire frame carries no
        path, and the daemon log keeps the detail. A refused request stays
        an error, without exposing subprocess output.
        """
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            result = await self._dispatch(msg)
        except (
            ValueError,
            KeyError,
            OSError,
            RuntimeError,
            subprocess.SubprocessError,
        ) as exc:
            await reply.reject_or_fault(exc)
            return
        await reply.send({"type": "worker_result", "result": result})
