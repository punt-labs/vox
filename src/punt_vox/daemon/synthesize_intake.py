"""Parse a synthesize message and fill its voice, answering the client on failure."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.speech_reply import SpeechReply
from punt_vox.daemon.speech_request import SpeechRequest

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.daemon.voice_selection.speech_defaults import SpeechDefaults

__all__ = ["SynthesizeIntake"]

logger = logging.getLogger(__name__)


@final
class SynthesizeIntake:
    """Turn a wire message into a request, in the two steps a call may cut between.

    Parsing needs nothing from the host, so it runs first. Filling the unset
    provider, model and voice reads the held choice, which can refuse on a host
    with nothing to speak with; the handler fills only a request that will be
    played. Each step answers the client itself when it fails and returns
    ``None``, so the connection stays open.
    """

    __slots__ = ("_defaults",)

    _defaults: SpeechDefaults

    def __new__(cls, defaults: SpeechDefaults) -> Self:
        """Create an intake that fills from *defaults*."""
        self = super().__new__(cls)
        self._defaults = defaults
        return self

    @staticmethod
    async def parsed(
        msg: dict[str, object], websocket: WebSocket
    ) -> SpeechRequest | None:  # None: the client has been told why
        """Return the parsed request.

        A malformed request is rejected: the client is answered and the call
        ends without closing the connection.
        """
        try:
            return SpeechRequest.from_msg(msg, websocket)
        except ValueError as exc:
            # WireReply makes a gone-peer send a clean no-op, matching the siblings.
            await SpeechReply(websocket, str(msg.get("id", ""))).error(exc)
        return None

    async def filled(self, req: SpeechRequest) -> SpeechRequest | None:
        """Return *req* with its unset provider, model and voice filled.

        A fault reading the held choice (a roster fetch, the store file) is a
        daemon fault: the client is answered and the call ends. ``None`` means
        the client has been told why.
        """
        reply = SpeechReply(req.websocket, req.request_id)
        try:
            return await req.resolved(self._defaults)
        except ValueError as exc:
            await reply.error(exc)
        except Exception as exc:  # PY-EH-6 request-handler boundary: keep the socket
            logger.exception("Synthesize failed to read the voice choice")
            await reply.fault(exc)
        return None
