"""The ``select_voice`` wire op: one partial choice in, the whole choice out."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_selection.catalogue import ProviderCatalogue
from punt_vox.daemon.voice_selection.request import VoiceRequest
from punt_vox.daemon.voice_selection.selector import VoiceSelector
from punt_vox.daemon.voice_selection.store import SelectionStore
from punt_vox.daemon.wire_fault import SafeFault
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

__all__ = ["SelectVoiceHandler"]

logger = logging.getLogger(__name__)


@final
class SelectVoiceHandler:
    """Answer ``select_voice`` from the daemon's one :class:`VoiceSelector`.

    Request::

        {"type": "select_voice", "id": "<hex>",
         "provider": "<name>" | "model": "<name>" | "voice": "<name>" | none}

    Reply: a ``voice_selection`` frame, ``VoiceSelection.to_wire``. A request
    naming more than one field, a non-string field or an unknown provider is
    rejected with an error frame.
    """

    __slots__ = ("_selector",)

    _selector: VoiceSelector

    def __new__(cls, selector: VoiceSelector) -> Self:
        """Create a handler over *selector*."""
        self = super().__new__(cls)
        self._selector = selector
        return self

    @classmethod
    def installed(cls) -> Self:
        """Return the handler over this machine's providers and the daemon's store."""
        return cls(VoiceSelector(ProviderCatalogue(), SelectionStore.installed()))

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Apply the request off the event loop and reply with the whole choice."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            request = VoiceRequest.from_wire(msg)
            # A roster fetch may reach a provider's API, so it runs in a thread.
            selection = await asyncio.to_thread(self._selector.select, request)
        except (ValueError, LookupError, OSError) as exc:
            await reply.reject_or_fault(exc)
            return
        except Exception:  # PY-EH-6 request-handler boundary: must not tear the socket
            # A provider SDK can raise outside the trio (boto3 ClientError); log the
            # traceback and answer a generic fault.
            logger.exception("select_voice failed id=%r", reply.request_id)
            await reply.fault(SafeFault.opaque("operation failed"))
            return
        await reply.send(selection.to_wire())
