"""The Vox panel on Lux's real Hub, reached through Lux's own client."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from _private_hub import (
    HERE,
    THERE,
    Held,
    HeldAnswer,
    Outage,
    PrivateHub,
    closing,
    end_servers,
    frames_read,
    handled,
)
from _waiting import running, until
from punt_lux.applets.identity import AppletIdentity

from panel.lux_window import Panel
from punt_vox.core.types.voice_selection import VoiceTriple
from punt_vox.panel.leg import VoxPanelLeg
from punt_vox.panel.topics import PanelTopic

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from contextlib import AbstractAsyncContextManager
    from pathlib import Path

pytestmark = pytest.mark.subprocess


@pytest.fixture
def panel(tmp_path: Path) -> Panel:
    """Return the panel's settings and service; the leg below is its own."""
    return Panel(tmp_path / "repo")


def _serving(panel: Panel) -> AbstractAsyncContextManager[None]:
    """Run the panel's leg with the clients the applet itself uses."""
    identity = AppletIdentity.for_session("vox-panel", 1).client
    return running(
        VoxPanelLeg(identity, panel.service, topics=tuple(PanelTopic)).serve()
    )


@pytest.fixture
async def hub(
    monkeypatch: pytest.MonkeyPatch, panel: Panel
) -> AsyncGenerator[PrivateHub]:
    """Return a Hub in whose menu the Vox entry appears."""
    async with PrivateHub.running(monkeypatch) as started, _serving(panel):
        yield started


async def test_it_opens_in_the_room_of_the_click(hub: PrivateHub, panel: Panel) -> None:
    await hub.click(panel.service.entry.callback_id, HERE)
    view = await hub.until(lambda view: bool(view.rooms))
    assert view.rooms == (HERE,)


async def test_an_open_panel_stays_in_its_room(hub: PrivateHub, panel: Panel) -> None:
    # Only the scene of each click carries a launch, and the second one reaches the Hub.
    entry = panel.service.entry.callback_id
    await hub.click(entry, HERE)
    await hub.until(lambda view: bool(view.rooms))
    await hub.click(entry, THERE)
    view = await hub.until(lambda view: len(view.launched) == 2)
    assert [sent.rpartition("/")[0] for sent in view.launched] == ["PUT /scenes"] * 2
    await asyncio.sleep(0.5)
    assert (await hub.look()).rooms == (HERE,)


async def test_a_closed_panel_opens_in_the_room_of_the_next_click(
    hub: PrivateHub, panel: Panel
) -> None:
    entry = panel.service.entry.callback_id
    await hub.click(entry, HERE)
    await hub.until(lambda view: bool(view.rooms))
    await hub.close()
    await hub.until(lambda view: not view.rooms)

    await hub.click(entry, THERE)
    view = await hub.until(lambda view: bool(view.rooms))
    assert view.rooms == (THERE,)


async def test_a_click_right_behind_the_close_opens_it(
    hub: PrivateHub, panel: Panel
) -> None:
    entry = panel.service.entry.callback_id
    await hub.click(entry, HERE)
    await hub.opened_in(HERE)
    for room in (THERE, HERE) * 3:
        await hub.close()
        await hub.click(entry, room)
        await hub.opened_in(room)


async def test_a_click_read_in_one_go_with_the_close_before_it_opens_it(
    hub: PrivateHub, panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = frames_read(monkeypatch)
    entry = panel.service.entry.callback_id
    await hub.click(entry, HERE)
    await hub.opened_in(HERE)
    await hub.at_once({"do": "close"}, {"do": "click", "entry": entry, "room": THERE})
    await until(lambda: "turn" in read)
    assert read == ["click", "close", "click", "turn"]
    await hub.opened_in(THERE)


async def test_a_close_read_in_one_go_with_the_click_before_it_closes_it(
    hub: PrivateHub, panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = frames_read(monkeypatch)
    entry = panel.service.entry.callback_id
    await hub.click(entry, HERE)
    await hub.opened_in(HERE)
    await hub.at_once({"do": "click", "entry": entry, "room": THERE}, {"do": "close"})
    await until(lambda: "turn" in read)
    assert read == ["click", "click", "close", "turn"]
    await hub.until(lambda view: not view.rooms)
    await asyncio.sleep(0.5)
    assert (await hub.look()).rooms == ()


@pytest.mark.parametrize("seconds", [0.5, 3.0])
async def test_a_close_and_a_click_during_an_unanswered_show_keep_their_order(
    hub: PrivateHub, panel: Panel, monkeypatch: pytest.MonkeyPatch, seconds: float
) -> None:
    show = HeldAnswer.of_first_show(monkeypatch)
    read, taken = frames_read(monkeypatch), handled(monkeypatch)
    entry = panel.service.entry.callback_id
    await hub.click(entry, HERE)
    await hub.opened_in(HERE)
    await show.begun()
    await hub.close()
    await hub.click(entry, THERE)
    await until(lambda: read.count("click") == 2)
    assert [frame for frame in read if frame != "turn"] == ["click", "close", "click"]
    await asyncio.sleep(seconds)
    show.release()
    assert taken == ["click"]  # vox's loop has not run since the release
    await hub.opened_in(THERE)
    assert taken == ["click", "close", "click"]


@pytest.mark.parametrize("seconds", [0.5, 3.0])
async def test_a_close_owed_from_an_outage_waits_for_an_unanswered_show(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, seconds: float
) -> None:
    outage, show = Outage(monkeypatch), HeldAnswer.of_first_show(monkeypatch)
    read, taken = frames_read(monkeypatch), handled(monkeypatch)
    entry = panel.service.entry.callback_id
    async with PrivateHub.running(monkeypatch) as hub, _serving(panel):
        await hub.click(entry, HERE)
        await hub.opened_in(HERE)
        await show.begun()
        await outage.begin()
        await hub.close()
        await hub.until(lambda view: not view.rooms)
        outage.over.set()
        await until(outage.owed.is_set)
        await asyncio.sleep(seconds)
        show.release()
        assert taken == ["click"]  # vox's loop has not run since the release
        await until(lambda: taken == ["click", "close"])
        assert "close" not in read  # only the handshake told vox

        await hub.click(entry, THERE)
        await hub.opened_in(THERE)
        view = await hub.look()
        assert view.launched == ("PUT /scenes/vox.panel",) * 2
    assert taken == ["click", "close", "click"]


async def test_a_click_waits_until_vox_hears_of_the_close_before_it(
    hub: PrivateHub, panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The closed panel went another way first, so only the order of the two keeps the
    # late close from ending the panel that the click opens.
    news = Held.news(monkeypatch)
    read, taken = frames_read(monkeypatch), handled(monkeypatch)
    entry = panel.service.entry.callback_id
    await hub.click(entry, HERE)
    await hub.opened_in(HERE)
    await hub.close()
    await until(lambda: news.begun.is_set())
    await hub.clear()
    await hub.click(entry, THERE)
    await until(lambda: read.count("click") == 2)
    await asyncio.sleep(0.5)
    assert taken == ["click"]

    await news.finish()
    await hub.opened_in(THERE)
    assert taken == ["click", "close", "click"]
    panel.voxd.held = VoiceTriple("openai", "tts-1", "alloy")
    view = await hub.until(lambda view: "alloy" in "".join(view.contents))
    assert view.rooms == (THERE,)


async def test_a_click_made_while_the_closed_panel_is_removed_opens_it(
    hub: PrivateHub, panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    removal, taken = Held.removal(monkeypatch), handled(monkeypatch)
    entry = panel.service.entry.callback_id
    await hub.click(entry, HERE)
    await hub.until(lambda view: bool(view.rooms))
    await hub.close()
    await until(lambda: removal.begun.is_set())
    await hub.click(entry, THERE)
    await until(lambda: taken == ["click", "close", "click"])
    await removal.finish()
    await hub.opened_in(THERE)


async def test_a_refresh_reaches_the_open_panel_in_its_room(
    hub: PrivateHub, panel: Panel
) -> None:
    await hub.click(panel.service.entry.callback_id, HERE)
    await hub.until(lambda view: bool(view.rooms))
    panel.voxd.held = VoiceTriple("openai", "tts-1", "alloy")
    view = await hub.until(lambda view: "alloy" in "".join(view.contents))
    assert (view.rooms, len(view.launched)) == ((HERE,), 1)


async def test_a_control_of_the_open_panel_works(hub: PrivateHub, panel: Panel) -> None:
    await hub.click(panel.service.entry.callback_id, HERE)
    await hub.until(lambda view: bool(view.rooms))
    await hub.press("vox.panel.notify", "value_changed", 2)
    await hub.until(lambda view: panel.store.read().notify == "c")


async def test_every_client_shares_one_end_server(
    monkeypatch: pytest.MonkeyPatch, panel: Panel
) -> None:
    # The end server knows which window is open, was clicked or was closed. A client
    # with one of its own would show a closed panel again, or not know the click.
    built = end_servers(monkeypatch)
    async with PrivateHub.running(monkeypatch) as hub, _serving(panel):
        await hub.click(panel.service.entry.callback_id, HERE)
        await hub.until(lambda view: bool(view.rooms))
        panel.voxd.held = VoiceTriple("openai", "tts-1", "alloy")
        await hub.until(lambda view: "alloy" in "".join(view.contents))
        await hub.close()
        await hub.until(lambda view: not view.rooms)
    assert None not in built
    assert len(built) > 1
    assert len({id(ends) for ends in built}) == 1


async def test_a_hub_that_ends_beside_a_closed_panel_gives_the_test_its_error(
    panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    loses_a_cancel = closing(monkeypatch)

    async def fail() -> None:
        async with PrivateHub.running(monkeypatch) as hub, _serving(panel):
            await hub.click(panel.service.entry.callback_id, HERE)
            await hub.opened_in(HERE)
            await hub.close()
            await hub.until(lambda view: not view.rooms)
            try:
                await hub.at_once({"do": "close"})  # there is no window to close
            finally:
                await loses_a_cancel.wait()

    failing = asyncio.create_task(fail())
    await asyncio.wait([failing], timeout=20.0)
    assert failing.done(), "the panel still runs"
    with pytest.raises(AssertionError, match="the private Hub ended"):
        await failing
