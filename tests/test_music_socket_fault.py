"""A websocket fault under a music tool reaches the agent as an error envelope.

The tools catch only the client's own errors and ``OSError``, so the client has
to turn every ``WebSocketException`` into one of them. A real server fails the
real client here in each way a socket can: at the handshake, and under a
request with and without a closing frame.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from http import HTTPStatus
from threading import Thread
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from websockets.exceptions import ConnectionClosedError
from websockets.sync.server import ServerConnection, serve

from punt_vox.client.driver import SyncDriver
from punt_vox.client.gateway import ClientProgramGateway
from punt_vox.core.types.programs import Format
from punt_vox.mcp.music_phrases import MusicMarquee
from punt_vox.mcp.music_transport import TransportVerbs

if TYPE_CHECKING:
    from websockets.http11 import Request, Response


def _close_with_a_code(ws: ServerConnection) -> None:
    ws.recv()
    ws.close(1011, "daemon fault")


def _drop_the_socket(ws: ServerConnection) -> None:
    ws.recv()
    ws.socket.close()


def _refuse(ws: ServerConnection, _request: Request) -> Response:
    return ws.respond(HTTPStatus.FORBIDDEN, "bad token\n")


def _pause_against(port: int) -> dict[str, object]:
    """Return what the pause tool answers with the daemon on ``port``."""
    gateway = ClientProgramGateway(SyncDriver("127.0.0.1", port, "token"))
    verbs = TransportVerbs(Format.PLAYLIST, lambda: gateway, MusicMarquee())
    reply: dict[str, object] = json.loads(verbs.pause())
    return reply


@contextmanager
def _daemon(
    handler: Callable[[ServerConnection], None], *, refuses: bool = False
) -> Generator[int]:
    """Serve ``handler`` on a loopback port and yield the port."""
    process_request = _refuse if refuses else None
    with serve(handler, "127.0.0.1", 0, process_request=process_request) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.socket.getsockname()[1]
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("handler", [_close_with_a_code, _drop_the_socket])
def test_a_connection_lost_under_a_request_is_an_error_envelope(
    handler: Callable[[ServerConnection], None],
) -> None:
    with _daemon(handler) as port:
        reply = _pause_against(port)
    assert list(reply) == ["error"]
    assert "connection to voxd lost" in str(reply["error"])


def test_a_refused_handshake_is_an_error_envelope() -> None:
    with _daemon(_close_with_a_code, refuses=True) as port:
        reply = _pause_against(port)
    assert list(reply) == ["error"]
    assert "403" in str(reply["error"])


def test_a_connection_closed_before_the_send_is_an_error_envelope() -> None:
    ws = AsyncMock()
    ws.transport = MagicMock()
    ws.send.side_effect = ConnectionClosedError(None, None)
    connect = AsyncMock(return_value=ws)
    with patch("punt_vox.client.transport.websockets.asyncio.client.connect", connect):
        reply = _pause_against(1)
    assert list(reply) == ["error"]
    assert "connection to voxd lost" in str(reply["error"])
