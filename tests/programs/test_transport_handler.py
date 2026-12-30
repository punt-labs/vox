"""Tests for the shared fieldless transport wire adapter."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock

import pytest
from starlette.websockets import WebSocket

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.service import ProgramService
from punt_vox.daemon.programs.transport_handler import TransportHandler

from ._live_service import QuickSleeper, live_service, settle
from .conftest import make_service, seed_album

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("wire_type", "operation"),
    [
        ("program_next", "advance"),
        ("program_prev", "prev"),
        ("program_pause", "pause"),
        ("program_resume", "resume"),
        ("program_skip_back", "skip_back"),
        ("program_skip_forward", "skip_forward"),
    ],
)
async def test_dispatches_the_wire_type_to_its_bound_operation(
    wire_type: str, operation: str
) -> None:
    service = Mock(spec=ProgramService)
    action = getattr(service, operation)
    action.return_value = True
    websocket = AsyncMock(spec=WebSocket)
    handler = TransportHandler.handlers(service)[wire_type]

    await handler({"id": "1"}, websocket)

    action.assert_called_once_with()
    websocket.send_json.assert_awaited_once_with({"type": wire_type, "id": "1"})


@pytest.mark.parametrize(
    ("wire_type", "plays", "message"),
    [
        ("program_next", True, "No next track."),
        ("program_next", False, "Nothing playing."),
        ("program_prev", False, "Nothing playing."),
        ("program_skip_forward", False, "Nothing playing."),
    ],
)
async def test_a_refusal_says_why(
    tmp_path: Path, wire_type: str, *, plays: bool, message: str
) -> None:
    seed_album(tmp_path, 1)
    service = make_service(tmp_path)
    if plays:
        service.replay_album(AlbumId("a3f1c9"))
        await service.run_once()
    websocket = AsyncMock(spec=WebSocket)

    await TransportHandler.handlers(service)[wire_type]({"id": "1"}, websocket)

    _assert_refused(websocket, message)


@pytest.mark.parametrize("wire_type", ["program_skip_back", "program_skip_forward"])
async def test_a_skip_the_player_did_not_take_says_so(
    tmp_path: Path, wire_type: str
) -> None:
    seed_album(tmp_path, 1)
    async with live_service(tmp_path, QuickSleeper()) as (service, player):
        service.replay_album(AlbumId("a3f1c9"))
        await settle()
        player.become_not_ready()
        websocket = AsyncMock(spec=WebSocket)
        await TransportHandler.handlers(service)[wire_type]({"id": "1"}, websocket)
        _assert_refused(websocket, "The audio player is not ready; nothing moved.")

        player.become_ready()
        websocket = AsyncMock(spec=WebSocket)
        await TransportHandler.handlers(service)[wire_type]({"id": "2"}, websocket)
        websocket.send_json.assert_awaited_once_with({"type": wire_type, "id": "2"})


def _assert_refused(websocket: AsyncMock, message: str) -> None:
    reply = websocket.send_json.await_args
    assert reply is not None
    assert reply.args[0]["applied"] is False
    assert reply.args[0]["message"] == message
