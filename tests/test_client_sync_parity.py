"""Parity: every public async client method is reachable from sync code.

The music Program controls are driven by ``ClientProgramGateway``; every other
method has a same-named counterpart on ``VoxClientSync``.
"""

from __future__ import annotations

import inspect

import pytest

from punt_vox.client import VoxClient
from punt_vox.client_gateway import ClientProgramGateway
from punt_vox.client_sync import VoxClientSync

# Lifecycle methods the sync client replaces with context-manager handling.
EXEMPT = frozenset({"connect", "close"})

PROGRAM_PREFIX = "program_"


def _program_methods() -> frozenset[str]:
    return frozenset(
        name for name in _public_methods(VoxClient) if name.startswith(PROGRAM_PREFIX)
    )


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


def test_every_non_program_async_method_exists_on_sync_client() -> None:
    missing = (
        _public_methods(VoxClient)
        - _public_methods(VoxClientSync)
        - EXEMPT
        - _program_methods()
    )
    assert not missing, f"VoxClientSync lacks: {sorted(missing)}"


def test_program_gateway_drives_every_program_method() -> None:
    """A new program_* coroutine no gateway verb calls fails here."""
    source = inspect.getsource(ClientProgramGateway)
    missing = {name for name in _program_methods() if f"c.{name}(" not in source}

    assert _program_methods(), "VoxClient has no program_* methods to cover"
    assert not missing, f"ClientProgramGateway never calls: {sorted(missing)}"


def test_sync_client_does_not_duplicate_the_program_gateway() -> None:
    """The Program controls have one sync route, the gateway."""
    assert not _public_methods(VoxClientSync) & _program_methods()


@pytest.mark.parametrize(
    "name", sorted(_public_methods(VoxClient) & _public_methods(VoxClientSync))
)
def test_paired_methods_take_the_same_parameter_names(name: str) -> None:
    sync_only = SYNC_ONLY_PARAMETERS.get(name, frozenset())
    sync = tuple(p for p in _parameter_names(VoxClientSync, name) if p not in sync_only)

    assert sync == _parameter_names(VoxClient, name)
