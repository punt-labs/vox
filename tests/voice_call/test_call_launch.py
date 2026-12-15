"""Tests for ``CallLaunch`` -- the launcher contract the call handlers drive."""

from __future__ import annotations

from punt_vox.voxd.voice_call.call_launch import CallLaunch
from punt_vox.voxd.voice_call.launcher import CallLauncher


def _as_call_launch(launcher: CallLauncher) -> CallLaunch:
    """Type-check that the production launcher meets the contract (mypy, pyright)."""
    return launcher


def test_the_contract_names_what_the_handlers_call() -> None:
    contract = {name for name in vars(CallLaunch) if not name.startswith("_")}
    assert contract == {"launch", "stored_handoff", "teardown"}


def test_the_production_launcher_provides_every_contract_method() -> None:
    contract = {name for name in vars(CallLaunch) if not name.startswith("_")}
    assert all(callable(getattr(CallLauncher, name)) for name in contract)
