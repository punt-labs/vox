"""The ``vibe_nudge`` wire op: count one prompt, or start the count over."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.core.types.vibe_nudge import NudgeRequest
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.daemon.session_settings.settings import SessionSettings

__all__ = ["VibeNudgeHandler"]

logger = logging.getLogger(__name__)


@final
class VibeNudgeHandler:
    """Answer ``vibe_nudge`` from the daemon's one :class:`SessionSettings`.

    Request::

        {"type": "vibe_nudge", "id": "<hex>", "repo": "<directory>",
         "session": "<session id>", "reset": true | false}

    Reply: a ``vibe_nudge`` frame carrying the vibe ``mode``, the count
    ``before`` and after (``turns``), whether a reminder is ``due``, and
    ``error`` when the count could not be saved. A missing or mistyped field, a
    repo that is not absolute or an unusable session id is rejected with an error frame.
    """

    __slots__ = ("_settings",)

    _settings: SessionSettings

    def __new__(cls, settings: SessionSettings) -> Self:
        """Create a handler over *settings*."""
        self = super().__new__(cls)
        self._settings = settings
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Count the prompt off the event loop and reply with where it stands."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            request = NudgeRequest.from_wire(JsonObject.coerce(msg, "vibe_nudge"))
        except ValueError as exc:  # a missing or mistyped field, or a bad repo
            await reply.error(exc)
            return
        try:
            # The files are read and written, so this runs in a thread.
            result = await asyncio.to_thread(self._settings.nudge, request)
        except Exception as exc:  # PY-EH-6 request-handler boundary: keep the socket
            logger.exception("vibe_nudge failed id=%r", reply.request_id)
            await reply.fault(exc)
            return
        await reply.send(result.to_wire())
