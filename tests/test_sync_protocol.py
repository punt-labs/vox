"""SyncClient lists exactly the calls VoxClientSync offers, with its signatures."""

from __future__ import annotations

import inspect

from punt_vox.client.sync import VoxClientSync
from punt_vox.client.sync_protocol import SyncClient


def _public_calls(cls: type) -> dict[str, list[str]]:
    return {
        name: list(inspect.signature(member).parameters)
        for name, member in inspect.getmembers(cls, inspect.isfunction)
        if not name.startswith("_")
    }


def test_the_protocol_names_every_public_call_of_the_client() -> None:
    assert set(_public_calls(SyncClient)) == set(_public_calls(VoxClientSync))


def test_each_call_takes_the_parameters_the_client_takes() -> None:
    assert _public_calls(SyncClient) == _public_calls(VoxClientSync)
