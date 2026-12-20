"""Tests for :class:`CallComposition` -- the production call launcher factory."""

from __future__ import annotations

from contextlib import ExitStack, nullcontext
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

from punt_vox.daemon.call_composition import CallComposition, ProductionLaunchers
from punt_vox.daemon.call_line import CallLine
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.system_playback_host import SystemPlaybackHost
from punt_vox.daemon.voice_call.handlers import CallHandlers
from punt_vox.daemon.voice_call.launcher import CallLauncher
from punt_vox.daemon.voice_call.progress import ProgressEvents

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from punt_vox.daemon.voice_call.call_services import CallServices


def test_the_factory_builds_a_production_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("punt_vox.daemon.call_composition.calls_dir", lambda: tmp_path)
    services = cast("CallServices", Mock())
    launcher = ProductionLaunchers(nullcontext)(services, ProgressEvents())
    assert isinstance(launcher, CallLauncher)


def test_routes_carry_every_call_route() -> None:
    routes = CallComposition(
        PlaybackQueue(SystemPlaybackHost()),
        hold_music=nullcontext,
        call_line=CallLine(),
    ).routes()
    assert set(CallHandlers.ROUTES) <= routes.keys()


def test_routes_with_a_lifetime_register_the_shutdown_callbacks() -> None:
    composition = CallComposition(
        PlaybackQueue(SystemPlaybackHost()),
        hold_music=nullcontext,
        call_line=CallLine(),
    )
    lifetime = Mock(spec=ExitStack)
    composition.routes(lifetime)
    assert lifetime.callback.call_count == 2


def test_the_factory_repr_names_its_hold_music() -> None:
    assert repr(ProductionLaunchers(nullcontext)) == (
        f"ProductionLaunchers({nullcontext!r})"
    )
