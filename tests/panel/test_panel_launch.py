"""The Room of a Vox menu click reaches the scene that opens the panel, and no other."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, cast, final

import pytest
from punt_lux.client.window_launch import WindowLaunch
from test_lux_common.manual_clock import ManualClock, settle

from panel.lux_window import REFUSED, Panel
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


def _refusals(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    """Return the level and the text of each line that gives Lux's reason."""
    reason = "rejected: Room access unavailable"
    return [(r.levelno, r.message) for r in caplog.records if reason in r.message]


async def test_a_second_click_lux_refuses_leaves_the_panel_where_it_opened(
    session: _Session, clock: ManualClock, caplog: pytest.LogCaptureFixture
) -> None:
    # The second click arrives while the first is opening the panel.
    caplog.set_level(logging.DEBUG)
    session.lux.refused_launch = "there"
    session.lux.answers.clear()
    first = asyncio.create_task(session.click("here"))
    await settle()
    second = asyncio.create_task(session.click("there"))
    await settle()
    session.lux.answers.set()
    await asyncio.gather(first, second)
    await clock.advance(60)

    assert session.lux.launches == ["here", "there", ""]
    assert session.lux.window
    [(level, line)] = _refusals(caplog)
    assert level == logging.INFO
    assert "a menu click was refused" in line
    assert "asking Lux whether the window is open" in line


async def test_a_refused_click_with_no_panel_is_a_warning_that_says_so(
    session: _Session, clock: ManualClock, caplog: pytest.LogCaptureFixture
) -> None:
    session.lux.refused_launch = "here"
    await session.click("here")
    await clock.advance(60)

    assert (session.lux.launches, session.lux.window) == (["here"], {})
    [(level, line)] = _refusals(caplog)
    assert level == logging.WARNING
    assert "a menu click was refused" in line
    assert "the window did not open" in line


async def test_a_refused_click_after_an_opening_without_answer_asks_for_the_panel(
    session: _Session, clock: ManualClock, caplog: pytest.LogCaptureFixture
) -> None:
    # Nobody knows whether the first click opened the panel. The next scene asks Lux,
    # which has no window.
    caplog.set_level(logging.DEBUG)
    session.lux.refused_launch = "there"
    session.lux.is_down = True
    await session.click("here")
    session.lux.is_down = False
    await session.click("there")
    await clock.advance(60)

    assert (session.lux.launches, session.lux.window) == (["here", "there"], {})
    [(level, line)] = _refusals(caplog)
    assert level == logging.INFO
    assert "asking Lux whether the window is open" in line
    [gone] = [r for r in caplog.records if "not_found" in r.message]
    assert gone.levelno == logging.WARNING
    assert "the panel stays closed until the next click" in gone.message


async def test_a_refresh_lux_refuses_behind_a_refused_click_is_a_warning(
    session: _Session, caplog: pytest.LogCaptureFixture
) -> None:
    # Lux refuses the scene itself here, so the quiet line of the click must not hide
    # the refresh that fails behind it.
    await session.click("here")
    session.lux.refusal = REFUSED
    await session.click("there")
    said = [r for r in caplog.records if "rejected: bad field" in r.message]
    assert [r.levelno for r in said] == [logging.WARNING]
    assert "menu click" not in said[0].message
