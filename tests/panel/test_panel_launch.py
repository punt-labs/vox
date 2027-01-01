"""The Room of a Vox menu click reaches the scene that opens the panel, and no other."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast, final

import pytest
from punt_lux.client.window_launch import WindowLaunch
from test_lux_common.manual_clock import ManualClock

from panel.lux_window import Panel
from punt_vox.core.types.voice_selection import VoiceTriple
from punt_vox.panel.leg import VoxPanelLeg

if TYPE_CHECKING:
    from pathlib import Path

    from punt_lux.client import LuxClient
    from punt_lux.wire.model.client_identity import ClientIdentity


@final
class _Session:
    """A session's panel, clicked the way Lux's listener delivers a click."""

    def __init__(self, root: Path) -> None:
        self.panel = Panel(root)
        self.lux = self.panel.lux
        self.faults: list[Exception] = []  # what the next clients built raise
        self._leg = VoxPanelLeg(
            cast("ClientIdentity", object()),
            self.panel.service,
            topics=(),
            rest_factory=self._client,
        )

    async def click(self, launch: str) -> None:
        """Click Vox in the menu, in the Room that ``launch`` stands for."""
        with WindowLaunch(launch).serving():
            await self._leg._on_callback("vox-panel")
        await asyncio.gather(*self._leg._tasks)

    def _client(self) -> LuxClient:
        if self.faults:
            raise self.faults.pop()
        return cast("LuxClient", self.lux)


@pytest.fixture
async def clock(monkeypatch: pytest.MonkeyPatch) -> ManualClock:
    """Return the clock every retry of the test waits on."""
    return ManualClock(monkeypatch)


@pytest.fixture
async def session(tmp_path: Path, clock: ManualClock) -> _Session:
    """Return a session that has read its settings, whose panel was never opened."""
    started = _Session(tmp_path)
    await started.panel.runner.warmed()
    return started


async def test_a_click_opens_the_panel_in_the_room_of_the_click(
    session: _Session,
) -> None:
    await session.click("here")
    assert session.lux.launches == ["here"]


async def test_the_scene_behind_the_click_carries_no_launch(session: _Session) -> None:
    # The settings read behind the click find another provider, whose controls have
    # other ids, so the panel is sent whole a second time.
    await session.click("here")
    session.panel.voxd.held = VoiceTriple("openai", "tts-1", "alloy")
    await session.click("there")
    assert session.lux.launches == ["here", "there", ""]


async def test_a_click_on_an_open_panel_carries_its_own_launch(
    session: _Session,
) -> None:
    await session.click("here")
    await session.click("there")
    assert session.lux.launches == ["here", "there"]


async def test_a_retry_behind_a_click_that_sent_nothing_carries_no_launch(
    session: _Session, clock: ManualClock
) -> None:
    await session.click("here")
    session.faults = [RuntimeError("no client")]
    await session.click("there")
    await clock.advance(60)
    assert session.lux.launches == ["here", ""]


async def test_only_the_next_click_opens_a_panel_whose_opening_failed(
    session: _Session, clock: ManualClock
) -> None:
    session.lux.is_down = True
    await session.click("here")
    session.lux.is_down = False
    await clock.advance(60)
    assert (session.lux.launches, session.lux.window) == (["here"], {})

    await session.click("there")
    assert session.lux.launches == ["here", "there"]
    assert session.lux.window
