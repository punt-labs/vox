"""The Music window on Lux's real Hub, reached through Lux's own client."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, cast, final

import pytest
from _playback_doubles import UnusedPlaybackControls
from _private_hub import HERE, THERE, PrivateHub, end_servers

from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.music_player.composition import MusicPlayerSubsystem
from punt_vox.daemon.programs.change_signal import ChangeSignal

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from punt_vox.daemon.music_player.command_ports import ProgramSeam
    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]

pytestmark = pytest.mark.subprocess


@final
class _Daemon(UnusedPlaybackControls):
    """A daemon that plays nothing until it is told to."""

    def __init__(self) -> None:
        self.changes = ChangeSignal()
        self._now = ProgramStatus.idle()
        self._albums: tuple[Album, ...] = ()

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        return self._now

    def catalog_albums(self) -> tuple[Album, ...]:
        return self._albums

    def play(self, album: Album, status: ProgramStatus) -> None:
        self._albums, self._now = (album,), status
        self.changes.emit()

    @asynccontextmanager
    async def serving(self) -> AsyncGenerator[None]:
        """Run the Music window with the clients voxd itself uses."""
        music = MusicPlayerSubsystem(cast("ProgramSeam", self), self.changes)
        task = asyncio.create_task(music.run())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.fixture
def daemon() -> _Daemon:
    return _Daemon()


@pytest.fixture
async def hub(
    monkeypatch: pytest.MonkeyPatch, daemon: _Daemon
) -> AsyncGenerator[PrivateHub]:
    """Return a Hub in whose menu the Music entry appears."""
    async with PrivateHub.running(monkeypatch) as running, daemon.serving():
        yield running


async def test_it_opens_in_the_room_of_the_click(hub: PrivateHub) -> None:
    await hub.click("music", HERE)
    view = await hub.until(lambda view: bool(view.rooms))
    assert view.rooms == (HERE,)


async def test_a_closed_window_opens_in_the_room_of_the_next_click(
    hub: PrivateHub, daemon: _Daemon, album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    await hub.click("music", HERE)
    await hub.until(lambda view: bool(view.rooms))
    await hub.close()
    await hub.until(lambda view: not view.rooms)

    album = album_of("aa11bb")
    daemon.play(album, playing_of(album, 1, 3))
    await asyncio.sleep(0.5)
    assert (await hub.look()).rooms == ()

    await hub.click("music", THERE)
    view = await hub.until(lambda view: bool(view.rooms))
    assert view.rooms == (THERE,)


async def test_every_client_shares_one_end_server(
    monkeypatch: pytest.MonkeyPatch,
    daemon: _Daemon,
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
) -> None:
    # The end server knows which window is open, was clicked or was closed. A client
    # with one of its own would show a closed window again, or not know the click.
    built = end_servers(monkeypatch)
    async with PrivateHub.running(monkeypatch) as hub, daemon.serving():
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
