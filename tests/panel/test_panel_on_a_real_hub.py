"""The Vox panel on Lux's real Hub, reached through Lux's own client."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from _private_hub import HERE, THERE, PrivateHub, end_servers
from _waiting import running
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
        await asyncio.sleep(1.5)  # longer than the panel waits between settings checks
        await hub.close()
        await hub.until(lambda view: not view.rooms)
    assert None not in built
    assert len(built) > 1
    assert len({id(ends) for ends in built}) == 1
