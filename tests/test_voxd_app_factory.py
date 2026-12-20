"""Tests for punt_vox.testing.app_factory -- the daemon app wired for tests."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from punt_vox.daemon.health import DaemonHealth
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.system_playback_host import SystemPlaybackHost
from punt_vox.testing.app_factory import DaemonApp


def test_given_health_serves_the_health_route() -> None:
    playback = PlaybackQueue(SystemPlaybackHost())
    health = DaemonHealth(playback, lambda: 3, 0)

    with TestClient(DaemonApp(playback=playback, health=health).app()) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["active_sessions"] == 3


def test_default_health_counts_no_sessions() -> None:
    with TestClient(DaemonApp().app()) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["active_sessions"] == 0


def test_each_app_call_serves_the_health_it_was_built_with() -> None:
    playback = PlaybackQueue(SystemPlaybackHost())
    daemon = DaemonApp(health=DaemonHealth(playback, lambda: 2, 0))

    for _ in range(2):
        with TestClient(daemon.app()) as client:
            assert client.get("/health").json()["active_sessions"] == 2


def test_an_auth_token_closes_the_socket_to_strangers() -> None:
    with (
        TestClient(DaemonApp(auth_token="secret").app()) as client,
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/ws"),
    ):
        pass
