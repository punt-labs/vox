"""System-level WebSocket handlers: chime, voices, health."""
# pyright: reportPrivateUsage=false
# Internal module within the voxd package -- cross-module private access is expected.

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self

from punt_vox.models import MODEL_TABLE
from punt_vox.providers import get_provider
from punt_vox.voxd._parse import parse_optional_str, parse_required_str
from punt_vox.voxd.chimes import ChimeResolver
from punt_vox.voxd.dedup import ChimeDedup
from punt_vox.voxd.health import DaemonHealth
from punt_vox.voxd.playback import PlaybackItem, PlaybackQueue
from punt_vox.voxd.types import MessageHandler
from punt_vox.voxd.wire_fault import SafeFault
from punt_vox.voxd.wire_reply import WireReply

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.voxd.call_line import CallLine
    from punt_vox.voxd.output_health import OutputHealth
    from punt_vox.voxd.turn import TurnState

__all__ = ["ChimeHandler", "HealthHandler", "VoicesHandler"]

logger = logging.getLogger(__name__)


class ChimeHandler(MessageHandler):
    """Handle 'chime' messages: play a bundled chime sound."""

    __slots__ = (
        "_call_line",
        "_chime_dedup",
        "_chimes",
        "_playback",
    )

    _call_line: CallLine
    _chime_dedup: ChimeDedup
    _chimes: ChimeResolver
    _playback: PlaybackQueue

    def __new__(
        cls,
        *,
        chimes: ChimeResolver,
        chime_dedup: ChimeDedup,
        playback: PlaybackQueue,
        call_line: CallLine,
    ) -> Self:
        """Create a chime handler that yields to a live call on ``call_line``."""
        self = super().__new__(cls)
        self._call_line = call_line
        self._chimes = chimes
        self._chime_dedup = chime_dedup
        self._playback = playback
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Play a bundled chime; reply through the gone-peer-safe WireReply."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        signal = str(msg.get("signal", "done"))
        path = self._chimes.resolve(signal)
        if path is None:
            await reply.error(f"unknown chime: {signal}")
            return

        admission = self._call_line.admit()
        if admission.declined("chime", signal):
            await reply.send(self._call_line.declined_reply())
            return

        reserved_at = self._chime_dedup.reserve(signal)
        if reserved_at is None:
            logger.debug("Dedup: skipping duplicate chime %s", signal)
            await reply.send({"type": "done"})
            return

        done_event = asyncio.Event()
        item = PlaybackItem(
            path=path,
            request_id=f"chime:{signal}",
            notify=done_event,
            admission=admission,
        )
        await self._playback.enqueue(item)
        state = await self._acknowledge(reply, item)
        if item.turn.outcome == "failed":
            self._chime_dedup.forget(signal, reserved_at)
            await reply.fault(SafeFault.opaque(f"chime {signal} did not play"))
            return
        if item.turn.outcome == "dropped":
            await self._report_drop(reply, signal, reserved_at, state)
            return
        logger.info("played chime: %s", signal)
        await reply.send({"type": "done"})

    @staticmethod
    async def _acknowledge(reply: WireReply, item: PlaybackItem) -> TurnState:
        """Tell the client how its chime stands, then wait for the item to settle.

        A call may begin while the chime waits behind other audio, so the client
        hears "playing" once the chime holds the output, and "queued" if its
        time budget ran out first. A drop gets no acknowledgement.
        """
        state = await item.turn.wait("chime", item.admission)
        if state not in ("dropped", "failed"):
            await reply.send({"type": "playing" if state == "held" else "queued"})
            await item.notify.wait()
        return state

    async def _report_drop(
        self, reply: WireReply, signal: str, reserved_at: float, state: TurnState
    ) -> None:
        """Release the dedup window of a chime nobody heard, and tell the client."""
        self._chime_dedup.forget(signal, reserved_at)
        if state == "pending":
            logger.warning("chime %s was queued, then dropped by a call", signal)
        await reply.send(self._call_line.declined_reply())


class VoicesHandler(MessageHandler):
    """Handle 'voices' messages: list available voices."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create a voices handler."""
        return super().__new__(cls)

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """List available voices for the requested provider and model.

        ``provider`` is required on the wire (design §3.7): every
        client fills it from state via :class:`SessionSpec` before
        crossing, so a missing field is a hand-rolled caller and gets
        an id-stamped rejection here rather than a daemon-side guess.
        A known provider with no credentials raises
        :class:`ProviderUnavailableError` from inside
        :meth:`ProviderRegistry.get`; ``ValueError``-family exceptions
        (unknown provider name, unavailable credentials) route
        through ``error()`` with the sentence verbatim, so
        ``mic:voice`` and ``mic:unmute`` see the same message for the
        same underlying condition.
        """
        # Reply via WireReply (a gone peer no-ops, not a teardown), and parse inside
        # the try so domain failures classify like the store handlers.
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            name = parse_required_str(msg, "provider")
            model = (parse_optional_str(msg, "model") or "").strip()
            if model and name.lower() == "openai":
                MODEL_TABLE.validate(model, "openai")
            provider = get_provider(name, model=model or None)
            voice_list = await asyncio.to_thread(provider.list_voices)
        except (ValueError, LookupError, OSError) as exc:
            # Shared taxonomy: ValueError = rejected client request (WARNING),
            # LookupError/OSError = server-side fault (ERROR).
            await reply.reject_or_fault(exc)
            return
        except Exception:  # PY-EH-6 request-handler boundary: must not tear the socket
            # A provider SDK can raise outside the trio (boto3 ClientError); the
            # router has no guard, so log the traceback and reply a generic fault.
            logger.exception("voices op failed id=%r", reply.request_id)
            await reply.fault(SafeFault.opaque("operation failed"))
            return
        await reply.send({"type": "voices", "provider": name, "voices": voice_list})


class HealthHandler(MessageHandler):
    """Handle 'health' messages over the authenticated WebSocket."""

    __slots__ = ("_health", "_output_health")

    _health: DaemonHealth
    _output_health: OutputHealth | None

    def __new__(
        cls,
        *,
        health: DaemonHealth,
        output_health: OutputHealth | None = None,
    ) -> Self:
        """Create a health handler."""
        self = super().__new__(cls)
        self._health = health
        self._output_health = output_health
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Return the full health payload through the gone-peer-safe reply channel.

        Routing through :class:`WireReply` means a peer that disconnects before
        the payload lands yields a clean no-op instead of a raw ``send_json``
        raising into the router's broad guard and logging an uncorrelated
        "WebSocket error" traceback.
        """
        reply = WireReply(websocket, str(msg.get("id", "")))
        payload = self._health.full_payload()
        if msg.get("output_dirs") is True and self._output_health is not None:
            payload.update(await self._output_health.probe_within_budget() or {})
        payload["type"] = "health"
        await reply.send(payload)
