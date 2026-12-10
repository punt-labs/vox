"""Parity: every public async client method has a sync counterpart."""

from __future__ import annotations

import inspect

from punt_vox.client import VoxClient
from punt_vox.client_sync import VoxClientSync

# Lifecycle methods the sync client replaces with context-manager handling.
EXEMPT = frozenset({"connect", "close"})


def _public_methods(cls: type) -> frozenset[str]:
    return frozenset(
        name
        for name, _member in inspect.getmembers(cls, callable)
        if not name.startswith("_")
    )


def test_every_public_async_method_exists_on_sync_client() -> None:
    missing = _public_methods(VoxClient) - _public_methods(VoxClientSync) - EXEMPT
    assert not missing, f"VoxClientSync lacks: {sorted(missing)}"
