"""Tests for :class:`SyncDriver`: one operation per connection, from sync code."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from punt_vox.client.driver import SyncDriver
from punt_vox.client.vox_client import VoxClient
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.health import HealthStatus

_AUTH_VALUE = "t"

# The reply the operation returns; identity proves drive() passes it through.
_HEALTHY = MagicMock(spec=HealthStatus)


def _client() -> AsyncMock:
    """Return a mocked VoxClient whose connect and close are awaitable."""
    return AsyncMock(spec=VoxClient)


def test_drive_connects_runs_the_operation_and_closes() -> None:
    """drive() opens the connection, returns the op's result, then closes."""
    client = _client()
    client.health.return_value = _HEALTHY
    with patch("punt_vox.client.driver.VoxClient", return_value=client) as made:
        result = SyncDriver(host="h", port=1, token=_AUTH_VALUE).drive(
            lambda c: c.health()
        )

    assert result is _HEALTHY
    made.assert_called_once_with(host="h", port=1, token=_AUTH_VALUE)
    client.connect.assert_awaited_once_with()
    client.close.assert_awaited_once_with()


def test_drive_closes_when_the_operation_raises() -> None:
    """A failing operation still closes its connection and propagates."""
    client = _client()
    client.health.side_effect = VoxdProtocolError("bad reply")
    with (
        patch("punt_vox.client.driver.VoxClient", return_value=client),
        pytest.raises(VoxdProtocolError, match="bad reply"),
    ):
        SyncDriver(host="h").drive(lambda c: c.health())

    client.close.assert_awaited_once_with()


def test_drive_bound_expiring_raises_protocol_error() -> None:
    """A within_s bound that runs out reports no answer in time."""
    client = _client()

    async def never() -> str:
        await asyncio.sleep(10)
        return "late"

    client.health.side_effect = never
    with (
        patch("punt_vox.client.driver.VoxClient", return_value=client),
        pytest.raises(VoxdProtocolError),
    ):
        SyncDriver(host="h").drive(lambda c: c.health(), within_s=0.05)


@pytest.mark.asyncio
async def test_drive_inside_a_running_loop_uses_a_worker_thread() -> None:
    """Called from a running loop, drive() still completes the operation."""
    client = _client()
    client.health.return_value = _HEALTHY
    with patch("punt_vox.client.driver.VoxClient", return_value=client):
        result = SyncDriver(host="h").drive(lambda c: c.health())

    assert result is _HEALTHY
    client.close.assert_awaited_once_with()


def test_default_host_comes_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no host, the driver dials the VOXD_HOST default."""
    monkeypatch.setenv("VOXD_HOST", "envhost")
    client = _client()
    with patch("punt_vox.client.driver.VoxClient", return_value=client) as made:
        SyncDriver().drive(lambda c: c.health())

    made.assert_called_once_with(host="envhost", port=None, token=None)
