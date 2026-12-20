"""Tests for ``CallLaunch`` -- the launcher contract the call handlers drive."""

from __future__ import annotations

from punt_vox.daemon.voice_call.call_launch import CallLaunch
from punt_vox.daemon.voice_call.launcher import CallLauncher


def test_the_contract_names_what_the_handlers_call() -> None:
    contract = {name for name in vars(CallLaunch) if not name.startswith("_")}
    assert contract == {"launch", "stored_handoff", "teardown"}


def test_the_production_launcher_provides_every_contract_method() -> None:
    # The annotation is the type check: mypy and pyright reject the binding
    # if CallLauncher stops meeting the CallLaunch protocol.
    launcher_type: type[CallLaunch] = CallLauncher
    contract = {name for name in vars(CallLaunch) if not name.startswith("_")}
    assert all(callable(getattr(launcher_type, name)) for name in contract)
