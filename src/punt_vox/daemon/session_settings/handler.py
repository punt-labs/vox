"""The ``session_settings`` wire op: one settings change in, what landed out."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.types.session_settings import SettingsRequest
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.daemon.session_settings.settings import SessionSettings

__all__ = ["SessionSettingsHandler"]

logger = logging.getLogger(__name__)


@final
class SessionSettingsHandler:
    """Answer ``session_settings`` from the daemon's one :class:`SessionSettings`.

    Request::

        {"type": "session_settings", "id": "<hex>", "repo": "<repo root>",
         "notify": "n" | "y" | "c"  |  "speak": "y" | "n"
         |  "vibe": {"mood": "...", "tags": "...", "mode": "auto|manual|off"},
         "session": "<session id>"}

    ``session`` goes with a vibe only: it makes the vibe that session's own.

    Reply: a ``session_settings`` frame carrying the fields written, plus
    ``error`` when the files refused the change and ``warning`` for a notice the
    write raised. A request naming no setting or more than one, a value the
    setting cannot hold, a non-string field or a repo that is not absolute is
    rejected with an error frame. Anything else that goes wrong is a fault of
    the daemon, never a rejection of the client.
    """

    __slots__ = ("_settings",)

    _settings: SessionSettings

    def __new__(cls, settings: SessionSettings) -> Self:
        """Create a handler over *settings*."""
        self = super().__new__(cls)
        self._settings = settings
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Apply the request off the event loop and reply with what landed."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            request = SettingsRequest.from_wire(
                JsonObject.coerce(msg, "session_settings")
            )
        except ValueError as exc:  # a mistyped field, or an invalid request
            await reply.error(exc)
            return
        try:
            # The files are read and written, so this runs in a thread.
            result = await asyncio.to_thread(self._settings.apply, request)
        except Exception as exc:  # PY-EH-6 request-handler boundary: keep the socket
            logger.exception("session_settings failed id=%r", reply.request_id)
            await reply.fault(exc)
            return
        await reply.send(result.to_wire())
