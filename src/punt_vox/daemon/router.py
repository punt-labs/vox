"""WebSocket message routing for voxd."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
from collections import deque
from typing import TYPE_CHECKING, Self, cast, final

from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.daemon.types import MessageHandler

__all__ = ["WebSocketRouter", "WebSocketSession"]

logger = logging.getLogger(__name__)

_MAX_READ_AHEAD = 32


@final
class WebSocketSession:
    """Dispatch one handler at a time, watching for close during streams."""

    __slots__ = ("_frames", "_handlers", "_pending", "_socket")

    _frames: deque[str]
    _handlers: Mapping[str, MessageHandler]
    _pending: asyncio.Task[str] | None
    _socket: WebSocket

    def __new__(cls, socket: WebSocket, handlers: Mapping[str, MessageHandler]) -> Self:
        """Bind an accepted socket to its dispatch table."""
        self = super().__new__(cls)
        self._frames = deque()
        self._handlers = handlers
        self._pending = None
        self._socket = socket
        return self

    async def serve(self) -> None:
        """Dispatch frames in order until the connection closes."""
        try:
            while self._socket.application_state == WebSocketState.CONNECTED:
                await self._dispatch(await self._receive())
        finally:
            if self._pending is not None:
                self._pending.cancel()
                await asyncio.gather(self._pending, return_exceptions=True)

    async def _receive(self) -> str:
        if self._frames:
            return self._frames.popleft()
        pending, self._pending = self._pending, None
        return await (self._socket.receive_text() if pending is None else pending)

    async def _dispatch(self, raw: str) -> None:
        try:
            decoded: object = json.loads(raw)
        except json.JSONDecodeError:
            await self._error("invalid JSON")
            return
        if not isinstance(decoded, dict):
            await self._error("expected JSON object")
            return
        msg = cast("dict[str, object]", decoded)
        kind = str(msg.get("type", ""))
        handler = self._handlers.get(kind)
        if handler is None:
            await self._error(f"unknown message type: {kind}", str(msg.get("id", "")))
        elif kind in {"fetch", "program_list", "rec_list"}:
            await self._stream(handler, msg)
        else:
            await handler(msg, self._socket)

    async def _stream(self, handler: MessageHandler, msg: dict[str, object]) -> None:
        stream = asyncio.create_task(handler(msg, self._socket))
        try:
            await self._watch_stream(stream)
        except BaseException:
            stream.cancel()
            (e,) = await asyncio.gather(stream, return_exceptions=True)
            if isinstance(e, Exception) and not isinstance(e, WebSocketDisconnect):
                logger.error("%s teardown failed", str(msg["type"]).title(), exc_info=e)
            raise
        await stream

    async def _watch_stream(self, stream: asyncio.Task[None]) -> None:
        # ASGI delivers disconnect through receive, in FIFO order. Buffer while
        # watching the stream, but retain backpressure for a saturated pipeline.
        while len(self._frames) < _MAX_READ_AHEAD:
            pending = self._pending
            if pending is None:
                pending = self._pending = asyncio.create_task(
                    self._socket.receive_text()
                )
            done, _ = await asyncio.wait(
                (pending, stream), return_when=asyncio.FIRST_COMPLETED
            )
            if pending not in done:
                return
            error = pending.exception()
            if isinstance(error, WebSocketDisconnect):
                raise error
            if error is not None:
                # Let the ordered receive loop raise it after the buffered work.
                return
            self._frames.append(pending.result())
            self._pending = None
            if stream in done:
                return

    async def _error(self, message: str, request_id: str = "") -> None:
        await self._socket.send_json(
            {"type": "error", "id": request_id, "message": message}
        )


class WebSocketRouter:
    """Route WebSocket messages to handler callables for voxd."""

    __slots__ = (
        "_auth_token",
        "_client_count",
        "_handlers",
    )

    _auth_token: str | None
    _client_count: int
    _handlers: dict[str, MessageHandler]

    def __new__(
        cls,
        *,
        handlers: dict[str, MessageHandler],
        auth_token: str | None,
    ) -> Self:
        """Create a web socket router."""
        self = super().__new__(cls)
        self._handlers = handlers
        self._auth_token = auth_token
        self._client_count = 0
        return self

    # -- Properties ------------------------------------------------------------

    @property
    def client_count(self) -> int:
        """Return the number of connected WebSocket clients."""
        return self._client_count

    @property
    def handlers(self) -> dict[str, MessageHandler]:
        """Return the handler dispatch table."""
        return self._handlers

    # -- Connection handler ----------------------------------------------------

    async def handle_connection(self, websocket: WebSocket) -> None:
        """Route WebSocket messages received at /ws."""
        # Browsers always send Origin on a WebSocket handshake; vox's native
        # Python clients (CLI, hooks, MCP server, remote over VOXD_HOST/SSH) never
        # do. A present Origin is therefore a scripted cross-site connection
        # (CSWSH / DNS-rebinding) with no business reaching the audio daemon --
        # reject before inspecting the token, and log metadata only.
        if "origin" in websocket.headers:
            logger.warning("Rejected: unexpected Origin from %s", websocket.client)
            await websocket.close(code=1008)
            return

        if not self._check_auth(websocket):
            # Client metadata only -- never the token, supplied or expected.
            logger.warning("Auth rejected: connection from %s", websocket.client)
            await websocket.close(code=1008)
            return

        await websocket.accept()
        self._client_count += 1
        logger.debug("Client connected (total: %d)", self._client_count)

        try:
            await WebSocketSession(websocket, self._handlers).serve()
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("WebSocket error")
        finally:
            self._client_count -= 1
            logger.debug("Client disconnected (total: %d)", self._client_count)

    # -- Auth ------------------------------------------------------------------

    def _check_auth(self, websocket: WebSocket) -> bool:
        """Verify the auth token from query param."""
        if self._auth_token is None:
            return True  # No auth configured (tests)
        token = websocket.query_params.get("token", "")
        return hmac.compare_digest(token, self._auth_token)
