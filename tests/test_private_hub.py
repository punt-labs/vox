"""Tests for ``PrivateHub``: what a test is told when its Hub does not do its part."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import _private_hub
import pytest
from _private_hub import Held, PrivateHub
from punt_lux.client.frame import FrameAccessor

if TYPE_CHECKING:
    from pathlib import Path

    from _private_hub import HubView
    from punt_lux.wire.operations import Ok

pytestmark = pytest.mark.subprocess

_CANNOT_SERVE = """
import runpy
import uvicorn

async def serve(self, sockets=None):
    raise OSError("no port to serve on")

uvicorn.Server.serve = serve
runpy.run_path({program!r}, run_name="__main__")
"""


async def test_a_hub_that_cannot_serve_ends_with_its_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "broken_hub.py"
    broken.write_text(_CANNOT_SERVE.format(program=str(_private_hub._PROGRAM)))
    monkeypatch.setattr(_private_hub, "_PROGRAM", broken)
    with pytest.raises(AssertionError, match="the private Hub ended"):
        async with PrivateHub.running(monkeypatch):
            pass
    assert "no port to serve on" in capfd.readouterr().err


async def test_a_wait_that_ends_in_vain_shows_what_the_hub_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with PrivateHub.running(monkeypatch) as hub:
        monkeypatch.setattr(_private_hub, "_WITHIN_S", 0.2)
        with pytest.raises(AssertionError, match=r"HubView\(entries=\(\), rooms=\(\)"):
            await hub.until(lambda view: bool(view.rooms))


async def test_a_timeout_inside_a_wait_is_not_taken_for_its_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def holds(_view: HubView) -> bool:
        raise TimeoutError("the real cause")

    async with PrivateHub.running(monkeypatch) as hub:
        with pytest.raises(TimeoutError, match="the real cause"):
            await hub.until(holds)


async def test_a_held_step_that_fails_gives_the_test_its_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def remove(_frames: FrameAccessor, _frame_id: str) -> Ok:
        raise ValueError("the real cause")

    monkeypatch.setattr(FrameAccessor, "remove", remove)
    removal = Held.removal(monkeypatch)
    frames = cast("FrameAccessor", object())
    removing = asyncio.create_task(FrameAccessor.remove(frames, "vox.music"))
    with pytest.raises(ValueError, match="the real cause"):
        await removal.finish()
    with pytest.raises(ValueError, match="the real cause"):
        await removing
