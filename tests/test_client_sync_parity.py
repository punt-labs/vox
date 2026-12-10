"""Parity: every public async client method has a sync counterpart."""

from __future__ import annotations

import inspect

import pytest

from punt_vox.client import VoxClient
from punt_vox.client_sync import VoxClientSync

# Lifecycle methods the sync client replaces with context-manager handling.
EXEMPT = frozenset({"connect", "close"})


# Parameters only the sync client has: it bounds a whole call, connect included.
SYNC_ONLY_PARAMETERS = {"health": frozenset({"timeout"})}


def _public_methods(cls: type) -> frozenset[str]:
    return frozenset(
        name
        for name, _member in inspect.getmembers(cls, callable)
        if not name.startswith("_")
    )


def _parameter_names(cls: type, name: str) -> tuple[str, ...]:
    return tuple(inspect.signature(getattr(cls, name)).parameters)


def test_exempt_names_are_real_async_client_methods() -> None:
    """A stale exemption would hide a future gap behind a name that is gone."""
    assert _public_methods(VoxClient) >= EXEMPT


def test_every_public_async_method_exists_on_sync_client() -> None:
    missing = _public_methods(VoxClient) - _public_methods(VoxClientSync) - EXEMPT
    assert not missing, f"VoxClientSync lacks: {sorted(missing)}"


@pytest.mark.parametrize(
    "name", sorted(_public_methods(VoxClient) & _public_methods(VoxClientSync))
)
def test_paired_methods_take_the_same_parameter_names(name: str) -> None:
    sync_only = SYNC_ONLY_PARAMETERS.get(name, frozenset())
    sync = tuple(p for p in _parameter_names(VoxClientSync, name) if p not in sync_only)

    assert sync == _parameter_names(VoxClient, name)
