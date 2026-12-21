"""SyncClient lists exactly the calls VoxClientSync offers, with its signatures."""

from __future__ import annotations

import inspect

from punt_vox.client.sync import VoxClientSync
from punt_vox.client.sync_protocol import SyncClient


def _public_calls(cls: type) -> dict[str, tuple[object, ...]]:
    """Map each public method to its parameters (name, kind, default, annotation)."""
    calls: dict[str, tuple[object, ...]] = {}
    for name, member in inspect.getmembers(cls, inspect.isfunction):
        if name.startswith("_"):
            continue
        signature = inspect.signature(member)
        calls[name] = (
            tuple(
                (p.name, p.kind, p.default, p.annotation)
                for p in signature.parameters.values()
            ),
            signature.return_annotation,
        )
    return calls


def test_the_protocol_names_every_public_call_of_the_client() -> None:
    assert set(_public_calls(SyncClient)) == set(_public_calls(VoxClientSync))


def test_each_call_has_the_signature_the_client_has() -> None:
    protocol = _public_calls(SyncClient)
    client = _public_calls(VoxClientSync)
    assert {name: protocol[name] for name in client} == client
