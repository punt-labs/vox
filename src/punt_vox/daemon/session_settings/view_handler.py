"""The ``session_view`` wire op: a directory and session in, its settings out."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.types.session_view import ViewRequest
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.daemon.session_settings.settings import SessionSettings

__all__ = ["SessionViewHandler"]

logger = logging.getLogger(__name__)


@final
class SessionViewHandler:
    """Answer ``session_view`` from the daemon's one :class:`SessionSettings`.

    Request::

        {"type": "session_view", "id": "<hex>", "repo": "<directory>",
         "session": "<session id>"}

    ``session`` is left out by a plain shell. Reply: a ``session_view`` frame
    carrying ``notify``, ``speak``, the ``vibe`` in force and whether the
    directory is ``configured``, plus ``unreadable`` naming a file passed over.
    A missing or mistyped field, a repo that is not absolute or an unusable
    session id is rejected with an error frame.
    """

    __slots__ = ("_settings",)

    _settings: SessionSettings

    def __new__(cls, settings: SessionSettings) -> Self:
        """Create a handler over *settings*."""
        self = super().__new__(cls)
        self._settings = settings
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Read the settings off the event loop and reply with them."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            request = ViewRequest.from_wire(JsonObject.coerce(msg, "session_view"))
        except ValueError as exc:  # a missing or mistyped field, or a bad repo
            await reply.error(exc)
            return
        try:
            # The files are read, so this runs in a thread.
            result = await asyncio.to_thread(self._settings.view, request)
        except Exception as exc:  # PY-EH-6 request-handler boundary: keep the socket
            logger.exception("session_view failed id=%r", reply.request_id)
            await reply.fault(exc)
            return
        await reply.send(result.to_wire())
