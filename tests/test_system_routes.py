"""Tests for punt_vox.daemon.system_routes -- the subsystem-free route slice."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, cast, final

import pytest
from _voice_catalogue import FakeCatalogue

from punt_vox.core.types.voice_selection import VoiceTriple
from punt_vox.daemon.call_line import CallLine
from punt_vox.daemon.health import DaemonHealth
from punt_vox.daemon.mic_probe import MicProbeHandler
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.system_handlers import ChimeHandler, HealthHandler, VoicesHandler
from punt_vox.daemon.system_playback_host import SystemPlaybackHost
from punt_vox.daemon.system_routes import SystemRoutes
from punt_vox.daemon.voice_selection.handler import SelectVoiceHandler
from punt_vox.daemon.voice_selection.request import VoiceRequest
from punt_vox.daemon.voice_selection.selector import VoiceSelector
from punt_vox.daemon.voice_selection.store import SelectionStore

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.daemon.output_health import OutputHealth


@final
class _CollectingWs:
    __slots__ = ("_sent",)
    _sent: list[dict[str, object]]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._sent = []
        return self

    @property
    def sent(self) -> list[dict[str, object]]:
        return self._sent

    async def send_json(self, data: dict[str, object]) -> None:
        self._sent.append(data)


def _selector(tmp_path: Path) -> VoiceSelector:
    return VoiceSelector(FakeCatalogue(), SelectionStore(tmp_path / "selection.json"))


def _routes(tmp_path: Path, selector: VoiceSelector | None = None) -> SystemRoutes:
    playback = PlaybackQueue(SystemPlaybackHost())
    return SystemRoutes(
        playback=playback,
        call_line=CallLine(),
        health=DaemonHealth(playback, lambda: 0, 0),
        selector=selector or _selector(tmp_path),
    )


def test_handlers_returns_the_system_routes(tmp_path: Path) -> None:
    routes = _routes(tmp_path).handlers()

    assert set(routes) == {
        "chime",
        "voices",
        "select_voice",
        "session_settings",
        "session_view",
        "vibe_nudge",
        "health",
        "mic_probe",
    }
    assert isinstance(routes["chime"], ChimeHandler)
    assert isinstance(routes["voices"], VoicesHandler)
    assert isinstance(routes["select_voice"], SelectVoiceHandler)
    assert isinstance(routes["health"], HealthHandler)
    assert isinstance(routes["mic_probe"], MicProbeHandler)


@pytest.mark.asyncio
async def test_the_select_voice_route_changes_the_selector_it_is_given(
    tmp_path: Path,
) -> None:
    """One selector serves the route, so speech and select_voice share a choice."""
    selector = _selector(tmp_path)
    ws = _CollectingWs()

    await _routes(tmp_path, selector).handlers()["select_voice"](
        {"type": "select_voice", "id": "s", "voice": "roger"}, cast("WebSocket", ws)
    )

    held = await asyncio.to_thread(selector.select, VoiceRequest.from_wire({}))
    assert held.triple == VoiceTriple("elevenlabs", "v3", "roger")


@pytest.mark.asyncio
async def test_the_health_route_carries_the_output_health_probe(
    tmp_path: Path,
) -> None:
    """A health request with output_dirs set answers with the output probe's fields."""

    class _OutputHealth:
        async def probe_within_budget(self) -> dict[str, object]:
            return {"output_dirs": {"music": "writable"}}

    playback = PlaybackQueue(SystemPlaybackHost())
    routes = SystemRoutes(
        playback=playback,
        call_line=CallLine(),
        health=DaemonHealth(playback, lambda: 0, 0),
        selector=_selector(tmp_path),
        output_health=cast("OutputHealth", _OutputHealth()),
    ).handlers()
    ws = _CollectingWs()
    await routes["health"](
        {"type": "health", "id": "h1", "output_dirs": True}, cast("WebSocket", ws)
    )

    (reply,) = ws.sent
    assert reply["type"] == "health"
    assert reply["id"] == "h1"
    assert reply["output_dirs"] == {"music": "writable"}
