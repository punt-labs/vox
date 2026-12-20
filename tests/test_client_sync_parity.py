"""Parity: every public async client method is reachable from sync code.

``VoxClient``'s methods each have a same-named counterpart on ``VoxClientSync``;
``ProgramClient``'s music Program coroutines are each run by a
``ClientProgramGateway`` verb.
"""

from __future__ import annotations

import inspect

import pytest

from punt_vox.client.gateway import ClientProgramGateway
from punt_vox.client.programs import ProgramClient
from punt_vox.client.sync import VoxClientSync
from punt_vox.client.vox_client import VoxClient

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


def test_program_gateway_runs_every_program_coroutine() -> None:
    """A new ProgramClient coroutine that no gateway verb runs fails here."""
    verbs = _public_methods(ProgramClient)
    source = inspect.getsource(ClientProgramGateway)
    missing = {name for name in verbs if f"self._programs(c).{name}(" not in source}

    assert verbs, "ProgramClient has no public coroutines to cover"
    assert not missing, f"ClientProgramGateway never runs: {sorted(missing)}"


def test_gateway_verbs_match_the_program_coroutines() -> None:
    """The sync gateway and the async client name each verb the same way."""
    gateway = _public_methods(ClientProgramGateway) - {"to_daemon"}

    assert gateway == _public_methods(ProgramClient)


@pytest.mark.parametrize(
    "name", sorted(_public_methods(VoxClient) & _public_methods(VoxClientSync))
)
def test_paired_methods_take_the_same_parameter_names(name: str) -> None:
    sync_only = SYNC_ONLY_PARAMETERS.get(name, frozenset())
    sync = tuple(p for p in _parameter_names(VoxClientSync, name) if p not in sync_only)

    assert sync == _parameter_names(VoxClient, name)


@pytest.mark.parametrize("name", sorted(_public_methods(ProgramClient)))
def test_gateway_verbs_take_the_same_parameter_names(name: str) -> None:
    assert _parameter_names(ClientProgramGateway, name) == _parameter_names(
        ProgramClient, name
    )
