"""Tests for the ``program_settings`` wire handler."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from starlette.websockets import WebSocket

from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.programs.settings_handler import SettingsHandler

from .conftest import make_service

if TYPE_CHECKING:
    from pathlib import Path


async def _reply(handler: SettingsHandler, **fields: object) -> dict[str, object]:
    websocket = AsyncMock(spec=WebSocket)
    await handler({"id": "1", **fields}, websocket)
    websocket.send_json.assert_awaited_once()
    reply: dict[str, object] = websocket.send_json.await_args.args[0]
    return reply


async def test_a_change_is_made_and_the_reply_holds_every_setting(
    tmp_path: Path,
) -> None:
    service = make_service(tmp_path)

    reply = await _reply(SettingsHandler(service), kind="audiobook", speed=1.25)

    assert reply == {
        "type": "program_settings",
        "id": "1",
        "kind": "audiobook",
        "shuffle": False,
        "repeat": False,
        "speed": 1.25,
        "warning": None,
    }
    assert service.playback_settings(Format.AUDIOBOOK) == PlaybackSettings(speed=1.25)
    assert service.playback_settings(Format.PLAYLIST) == PlaybackSettings()


async def test_a_message_that_changes_nothing_reports(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    service.set_repeat(Format.PLAYLIST, on=True)

    reply = await _reply(SettingsHandler(service), kind="playlist")

    assert (reply["shuffle"], reply["repeat"], reply["speed"]) == (False, True, 1.0)


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"kind": "film"}, "film"),
        ({}, "kind"),
        ({"kind": "playlist", "speed": 2.0}, "1.00 to 1.50"),
        ({"kind": "playlist", "shuffle": "yes"}, "boolean"),
    ],
)
async def test_a_malformed_message_is_refused_and_changes_nothing(
    tmp_path: Path, fields: dict[str, object], reason: str
) -> None:
    service = make_service(tmp_path)

    reply = await _reply(SettingsHandler(service), **fields)

    assert reply["type"] == "error"
    assert reason in str(reply["message"])
    assert service.playback_settings(Format.PLAYLIST) == PlaybackSettings()
