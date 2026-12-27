"""Tests for VoxLuxClients: the explicit app identity and its two client factories.

The concrete clients reach a real luxd, so the tests assert the factory shape and
that both legs fail loud when luxd is down (the state the subscription's run loop
retries and the publisher/menu swallow).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest
from punt_lux.client import LuxClient
from punt_lux.client.end_server import EndServer
from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.kernel.connection_identity import ConnectionSeed
from punt_lux.kernel.local_host import LocalHost

from punt_vox.daemon.music_player.hub_ports import LuxClientFactory
from punt_vox.daemon.music_player.lux_clients import VoxLuxClients

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_lux.wire.model.client_identity import ClientIdentity


def _no_port(_self: object) -> None:
    """Stand in for ``HubPaths.read_port`` when luxd is down (no port file)."""


def _port_8080(_self: object) -> int:
    """Stand in for ``HubPaths.read_port`` resolving luxd's REST port."""
    return 8080


def _port_9090(_self: object) -> int:
    """Stand in for ``HubPaths.read_port`` resolving luxd's hub port."""
    return 9090


def _identity_on(host: str, monkeypatch: pytest.MonkeyPatch) -> ClientIdentity:
    """Return the identity ``VoxLuxClients`` declares on a machine named ``host``.

    The machine name is read once per process and cached, so the cache is cleared
    on both sides of the read; the facade's constructor is replaced by a recorder
    because a real one would dial luxd.
    """
    monkeypatch.setattr("socket.gethostname", lambda: host)
    LocalHost.name.cache_clear()
    declared: list[ClientIdentity] = []

    def capture(identity: ClientIdentity, *, ends: EndServer | None) -> object:
        declared.append(identity)
        return object()

    monkeypatch.setattr(LuxClient, "for_identity", capture)
    try:
        VoxLuxClients().client()
    finally:
        LocalHost.name.cache_clear()
    return declared[0]


def test_voxd_on_two_machines_gets_two_connection_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A voxd on another machine reaching this hub through an ssh tunnel arrives
    # from loopback; only its declared host keeps its scene and menu apart.
    here = _identity_on("studio", monkeypatch)
    there = _identity_on("build-box", monkeypatch)
    here_id = ConnectionSeed(here.model_dump()).connection_id
    there_id = ConnectionSeed(there.model_dump()).connection_id
    assert here_id != there_id


def test_voxd_declares_its_machine_name_as_its_lux_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity = _identity_on("studio", monkeypatch)
    assert identity.host == "studio"


def test_voxd_declares_vox_player_as_its_friendly_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity = _identity_on("studio", monkeypatch)
    assert identity.friendly == "Vox Player"


def test_voxd_keeps_voxd_as_its_program_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity = _identity_on("studio", monkeypatch)
    assert identity.name == "voxd"


def test_lux_calls_voxd_vox_player_everywhere_it_names_the_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Lux titles a client's Details window with its program name.
    identity = _identity_on("studio", monkeypatch)
    assert identity.program == "Vox Player"


def test_voxd_connection_id_is_the_one_its_declared_host_seeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The hub derives the id from the declaration it reads; the declared host must
    # be one of the fields that seed it, not a label beside it.
    identity = _identity_on("studio", monkeypatch)
    declaration = {"kind": "app", "name": "voxd", "host": "studio"}
    assert identity.connection_id == ConnectionSeed(declaration).connection_id


def test_vox_lux_clients_is_a_client_factory() -> None:
    assert isinstance(VoxLuxClients(), LuxClientFactory)


def test_serving_clients_hand_the_end_server_to_every_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The Music frame is owner-ended: a client without the end server is refused
    # the show, so the facade and the listener must both carry it.
    ends = EndServer(None)
    handed: list[EndServer | None] = []

    def capture(identity: ClientIdentity, *, ends: EndServer | None) -> object:
        handed.append(ends)
        return object()

    monkeypatch.setattr(LuxClient, "for_identity", capture)
    VoxLuxClients().serving(ends).client()
    assert handed == [ends]


def test_client_raises_when_luxd_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("punt_lux.kernel.hub_paths.HubPaths.read_port", _no_port)
    with pytest.raises(HubUnavailableError):
        VoxLuxClients().client()


def test_hub_raises_when_luxd_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("punt_lux.kernel.hub_paths.HubPaths.read_port", _no_port)

    async def on_event(topic: str, payload: Mapping[str, object]) -> None: ...

    async def on_callback(callback_id: str) -> None: ...

    async def on_connect() -> None: ...

    with pytest.raises(HubUnavailableError):
        VoxLuxClients().hub(on_event, on_callback, on_connect)


def test_client_logs_the_connect_with_resolved_port(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The connecting audit line names the resolved port so a grep of vox.log shows
    # exactly where each leg reached luxd.
    monkeypatch.setattr("punt_lux.kernel.hub_paths.HubPaths.read_port", _port_8080)
    with caplog.at_level(logging.DEBUG):
        VoxLuxClients().client()
    connecting = [
        r
        for r in caplog.records
        if "[lux]" in r.getMessage() and "connecting REST" in r.getMessage()
    ]
    assert connecting
    assert "port 8080" in connecting[-1].getMessage()


def test_hub_logs_the_connect_with_resolved_port(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("punt_lux.kernel.hub_paths.HubPaths.read_port", _port_9090)

    async def on_event(topic: str, payload: Mapping[str, object]) -> None: ...

    async def on_callback(callback_id: str) -> None: ...

    async def on_connect() -> None: ...

    with caplog.at_level(logging.DEBUG):
        VoxLuxClients().hub(on_event, on_callback, on_connect)
    connecting = [
        r
        for r in caplog.records
        if "[lux]" in r.getMessage() and "connecting hub" in r.getMessage()
    ]
    assert connecting
    assert "port 9090" in connecting[-1].getMessage()
