"""The Music window on Lux's real Hub, reached through Lux's own client."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest
from _private_hub import HERE, THERE, PrivateHub, end_servers
from _waiting import running

from punt_vox.daemon.music_player.composition import MusicPlayerSubsystem

from .player_daemon import PlayerDaemon

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from contextlib import AbstractAsyncContextManager

    from punt_vox.core.types.programs.status import ProgramStatus
    from punt_vox.daemon.music_player.command_ports import ProgramSeam
    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]

pytestmark = pytest.mark.subprocess


@pytest.fixture
def daemon() -> PlayerDaemon:
    return PlayerDaemon()


def _serving(daemon: PlayerDaemon) -> AbstractAsyncContextManager[None]:
    """Run the Music window with the clients voxd itself uses."""
    service = cast("ProgramSeam", daemon)
    return running(MusicPlayerSubsystem(service, daemon.changes).run())


@pytest.fixture
async def hub(
    monkeypatch: pytest.MonkeyPatch, daemon: PlayerDaemon
) -> AsyncGenerator[PrivateHub]:
    """Return a Hub in whose menu the Music entry appears."""
    async with PrivateHub.running(monkeypatch) as started, _serving(daemon):
        yield started


async def test_it_opens_in_the_room_of_the_click(hub: PrivateHub) -> None:
    await hub.click("music", HERE)
    view = await hub.until(lambda view: bool(view.rooms))
    assert view.rooms == (HERE,)


async def test_an_open_window_stays_in_its_room(hub: PrivateHub) -> None:
    # Only the scene of each click carries a launch, and the second one reaches the Hub.
    await hub.click("music", HERE)
    await hub.until(lambda view: bool(view.rooms))
    await hub.click("music", THERE)
    view = await hub.until(lambda view: len(view.launched) == 2)
    assert view.launched == ("PUT /scenes/vox.music",) * 2
    await asyncio.sleep(0.5)
    assert (await hub.look()).rooms == (HERE,)


async def test_a_closed_window_opens_in_the_room_of_the_next_click(
    hub: PrivateHub,
) -> None:
    await hub.click("music", HERE)
    await hub.until(lambda view: bool(view.rooms))
    await hub.close()
    await hub.until(lambda view: not view.rooms)

    await hub.click("music", THERE)
    view = await hub.until(lambda view: bool(view.rooms))
    assert view.rooms == (THERE,)


async def test_every_client_shares_one_end_server(
    monkeypatch: pytest.MonkeyPatch,
    daemon: PlayerDaemon,
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
) -> None:
    # The end server knows which window is open, was clicked or was closed. A client
    # with one of its own would show a closed window again, or not know the click.
    built = end_servers(monkeypatch)
    async with PrivateHub.running(monkeypatch) as hub, _serving(daemon):
        await hub.click("music", HERE)
        await hub.until(lambda view: bool(view.rooms))
        album = album_of("aa11bb")
        daemon.play(album, playing_of(album, 1, 3))
        await asyncio.sleep(0.5)
        await hub.close()
        await hub.until(lambda view: not view.rooms)
    assert None not in built
    assert len(built) > 1
    assert len({id(ends) for ends in built}) == 1
