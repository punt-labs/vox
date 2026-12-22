"""The ``select_voice`` wire op: one partial choice in, the whole choice out."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.provider_errors import UnknownProviderError
from punt_vox.core.types.voice_request import InvalidSelectionRequestError
from punt_vox.daemon.voice_selection.catalogue import ProviderCatalogue
from punt_vox.daemon.voice_selection.request import VoiceRequest
from punt_vox.daemon.voice_selection.selector import VoiceSelector
from punt_vox.daemon.voice_selection.store import SelectionStore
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
         "provider": "<name>" | "model": "<name>" | "voice": "<name>" | none,
         "repo": "<repo root>" | none}

    Reply: a ``voice_selection`` frame, ``VoiceSelection.to_wire``. A request
    naming more than one field, a non-string field, an empty repo or an unknown
    provider is rejected with an error frame. Anything else that goes wrong --
    a provider's roster could not be fetched, the store could not be read or
    written -- is a fault of the daemon, never a rejection of the client.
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
        selector = VoiceSelector(
            ProviderCatalogue.installed(), SelectionStore.installed()
        )
        return cls(selector)

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Apply the request off the event loop and reply with the whole choice."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            request = VoiceRequest.from_wire(msg)
            # A roster fetch may reach a provider's API, so it runs in a thread.
            selection = await asyncio.to_thread(self._selector.select, request)
        except (InvalidSelectionRequestError, UnknownProviderError) as exc:
            await reply.error(exc)
            return
        except Exception as exc:  # PY-EH-6 request-handler boundary: keep the socket
            # A roster fetch can raise anything a provider SDK does (a ValueError, a
            # LookupError, boto3's ClientError) and the store an OSError: all are the
            # daemon's fault, so the reply is the safe fault frame, never a rejection.
            logger.exception("select_voice failed id=%r", reply.request_id)
            await reply.fault(exc)
            return
        await reply.send(selection.to_wire())
