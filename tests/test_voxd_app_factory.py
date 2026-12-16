"""Tests for punt_vox.voxd.app_factory -- the daemon app wired for tests."""

from __future__ import annotations

from starlette.testclient import TestClient

from punt_vox.voxd.app_factory import DaemonApp
from punt_vox.voxd.health import DaemonHealth
from punt_vox.voxd.playback import PlaybackQueue
from punt_vox.voxd.system_playback_host import SystemPlaybackHost


def test_given_health_serves_the_health_route() -> None:
    playback = PlaybackQueue(SystemPlaybackHost())
    health = DaemonHealth(playback, lambda: 3, 0)

    with TestClient(DaemonApp.build(playback=playback, health=health)) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["active_sessions"] == 3


def test_default_health_counts_no_sessions() -> None:
    with TestClient(DaemonApp.build()) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["active_sessions"] == 0
