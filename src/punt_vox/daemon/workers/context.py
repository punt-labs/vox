"""Compose workers, hook ingestion and voice calls around one context store."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, final

from punt_vox.daemon.hook_context_handlers import HookContextHandlers
from punt_vox.daemon.hook_sessions import HookContextStore
from punt_vox.daemon.voice_call.call_services import CallServices
from punt_vox.daemon.voice_call.handlers import CallHandlers
from punt_vox.daemon.voice_call.progress import ProgressEvents
from punt_vox.daemon.wire_reply import WireReply
from punt_vox.daemon.workers.allowlist_handlers import AllowlistHandlers
from punt_vox.daemon.workers.handlers import WorkerHandlers
from punt_vox.daemon.workers.wiring import WorkerSubsystem

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import ExitStack

    from starlette.websockets import WebSocket

    from punt_vox.daemon.call_line import CallLine
    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.types import MessageHandler
    from punt_vox.daemon.voice_call.call_launch import CallLaunch

logger = logging.getLogger(__name__)


@final
class WorkerContext:
    """Keep the shared hook store's identity inside the composition boundary."""

    __slots__ = ()

    @staticmethod
    def handlers(
        playback: PlaybackQueue,
        lifetime: ExitStack
        | None = None,  # PY-TS-14: standalone handlers lack a lifespan.
        *,
        launchers: Callable[[CallServices, ProgressEvents], CallLaunch],
        call_line: CallLine,
    ) -> dict[str, MessageHandler]:
        """Wire ingestion, workers and calls with one store and one worker actor."""
        store = HookContextStore()
        policy = WorkerSubsystem.policy()
        # The allowlist needs only the policy, so it stays live when the
        # worker actor fails to recover: an operator can still fix the policy.
        allowlist = AllowlistHandlers(policy).handlers()
        cleanup = WorkerSubsystem.cleanup()
        try:
            actor = WorkerSubsystem.recover(store, policy, cleanup)
        except Exception:
            logger.exception("Worker startup recovery failed")
            cleanup.recovery_failed()
            return {
                **WorkerContext._degraded(store),
                **allowlist,
                **cleanup.handlers(),
            }
        events = ProgressEvents()
        services = CallServices(actor, policy, playback, store)
        calls = CallHandlers(launchers(services, events), call_line)
        if lifetime is not None:
            lifetime.callback(actor.shutdown)
            # Registered second, so it runs first: the call ends while the
            # workers it controls still exist.
            lifetime.callback(calls.end_for_shutdown)
        return {
            **WorkerHandlers(actor).handlers(store, events),
            **allowlist,
            **cleanup.handlers(),
            **calls.handlers(),
        }

    @staticmethod
    def _degraded(store: HookContextStore) -> dict[str, MessageHandler]:
        unavailable = dict.fromkeys(
            (*WorkerHandlers.ROUTES, *CallHandlers.ROUTES, "worker_hook_admission"),
            WorkerContext._unavailable,
        )
        return {
            **HookContextHandlers(store).handlers(),
            **unavailable,
        }

    @staticmethod
    async def _unavailable(msg: dict[str, object], websocket: WebSocket) -> None:
        await WireReply(websocket, str(msg.get("id", ""))).error(
            "Worker startup recovery failed; check the daemon log"
        )
