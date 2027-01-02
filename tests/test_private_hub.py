"""Tests for ``PrivateHub``: what a test is told when its Hub does not do its part."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import _private_hub
import pytest
from _private_hub import HERE, Held, HeldAnswer, Outage, PrivateHub
from punt_lux.client.end_server import EndServer
from punt_lux.client.frame import FrameAccessor
from punt_lux.client.hub_client import LuxHubClient
from punt_lux.wire.operations import SceneShown

if TYPE_CHECKING:
    from pathlib import Path

    from _private_hub import HubView
    from punt_lux.wire.operations import Ok
    from websockets.asyncio.client import ClientConnection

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


async def _ended(hub: PrivateHub) -> int:
    """Return the exit status of a Hub that ends by itself."""
    async with asyncio.timeout(30.0):
        return await hub._process.wait()


async def test_an_action_that_fails_while_the_loop_is_stopped_is_told_at_once(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    async with PrivateHub.running(monkeypatch) as hub:
        with pytest.raises(AssertionError, match="the private Hub ended"):
            await hub.at_once({"do": "click", "entry": "no such entry", "room": HERE})
        assert await _ended(hub) == 1
    assert "KeyError: 'no such entry'" in capfd.readouterr().err


async def test_a_frame_that_is_never_sent_ends_the_hub(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(_private_hub, "_SENT_WITHIN_S", 0.1)
    async with PrivateHub.running(monkeypatch) as hub:
        with pytest.raises(AssertionError, match="the private Hub ended"):
            await hub.at_once({"do": "look"})  # it sends vox nothing
        assert await _ended(hub) == 1
    assert "0 of 1 frames sent within 0.1 seconds" in capfd.readouterr().err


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


async def test_a_hold_that_expires_fails_the_test_that_releases_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_private_hub, "_WITHIN_S", 0.05)
    answer = HeldAnswer.of_first_show(monkeypatch)
    shown = SceneShown(scene_id="vox.music")
    await asyncio.to_thread(EndServer(None).note_shown, object(), shown)
    with pytest.raises(AssertionError, match="the hold expired"):
        answer.release()


async def test_a_release_ahead_of_the_hold_fails_the_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer = HeldAnswer.of_first_show(monkeypatch)
    with pytest.raises(AssertionError, match="before the hold began"):
        answer.release()


@pytest.mark.parametrize("sessions", [1, 2], ids=["when closed", "before"])
async def test_an_outage_gives_the_test_the_error_that_ended_the_session(
    monkeypatch: pytest.MonkeyPatch, sessions: int
) -> None:
    closed = asyncio.Event()

    async def run(_listener: LuxHubClient, _connection: ClientConnection) -> None:
        if sessions == 1:
            await closed.wait()
        raise ValueError("the real cause")

    async def close() -> None:
        closed.set()

    monkeypatch.setattr(LuxHubClient, "_run_session", run)
    outage = Outage(monkeypatch)
    listener = cast("LuxHubClient", object())
    connection = cast("ClientConnection", SimpleNamespace(close=close))
    listening = [
        asyncio.create_task(LuxHubClient._run_session(listener, connection))
        for _ in range(sessions)
    ]
    await asyncio.sleep(0)
    with pytest.raises(ValueError, match="the real cause"):
        await outage.begin()
    for session in listening:
        with pytest.raises(ValueError, match="the real cause"):
            await session
