"""The Music window on Lux's real Hub, reached through Lux's own client."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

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


async def test_a_click_right_behind_the_close_opens_it(hub: PrivateHub) -> None:
    await hub.click("music", HERE)
    await hub.opened_in(HERE)
    for room in (THERE, HERE) * 3:
        await hub.close()
        await hub.click("music", room)
        await hub.opened_in(room)


async def test_a_click_read_in_one_go_with_the_close_before_it_opens_it(
    hub: PrivateHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = frames_read(monkeypatch)
    await hub.click("music", HERE)
    await hub.opened_in(HERE)
    await hub.at_once({"do": "close"}, {"do": "click", "entry": "music", "room": THERE})
    await until(lambda: "turn" in read)
    assert read == ["click", "close", "click", "turn"]
    await hub.opened_in(THERE)


async def test_a_close_read_in_one_go_with_the_click_before_it_closes_it(
    hub: PrivateHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = frames_read(monkeypatch)
    await hub.click("music", HERE)
    await hub.opened_in(HERE)
    await hub.at_once({"do": "click", "entry": "music", "room": THERE}, {"do": "close"})
    await until(lambda: "turn" in read)
    assert read == ["click", "click", "close", "turn"]
    await hub.until(lambda view: not view.rooms)
    await asyncio.sleep(0.5)
    assert (await hub.look()).rooms == ()


@pytest.mark.parametrize("seconds", [0.5, 3.0])
async def test_a_close_and_a_click_during_an_unanswered_show_keep_their_order(
    hub: PrivateHub, monkeypatch: pytest.MonkeyPatch, seconds: float
) -> None:
    show = HeldAnswer.of_first_show(monkeypatch)
    read, taken = frames_read(monkeypatch), handled(monkeypatch)
    await hub.click("music", HERE)
    await hub.opened_in(HERE)
    await show.begun()
    await hub.close()
    await hub.click("music", THERE)
    await until(lambda: read.count("click") == 2)
    assert [frame for frame in read if frame != "turn"] == ["click", "close", "click"]
    await asyncio.sleep(seconds)
    show.release()
    assert taken == ["click"]  # vox's loop has not run since the release
    await hub.opened_in(THERE)
    assert taken == ["click", "close", "click"]


@pytest.mark.parametrize("seconds", [0.5, 3.0])
async def test_a_close_owed_from_an_outage_waits_for_an_unanswered_show(
    daemon: PlayerDaemon, monkeypatch: pytest.MonkeyPatch, seconds: float
) -> None:
    outage, show = Outage(monkeypatch), HeldAnswer.of_first_show(monkeypatch)
    read, taken = frames_read(monkeypatch), handled(monkeypatch)
    async with PrivateHub.running(monkeypatch) as hub, _serving(daemon):
        await hub.click("music", HERE)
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

        await hub.click("music", THERE)
        await hub.opened_in(THERE)
        view = await hub.look()
        assert view.launched == ("PUT /scenes/vox.music",) * 2
    assert taken == ["click", "close", "click"]


async def test_a_click_waits_until_vox_hears_of_the_close_before_it(
    hub: PrivateHub,
    daemon: PlayerDaemon,
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The closed window went another way first, so only the order of the two keeps the
    # late close from ending the window that the click opens.
    news = Held.news(monkeypatch)
    read, taken = frames_read(monkeypatch), handled(monkeypatch)
    await hub.click("music", HERE)
    await hub.opened_in(HERE)
    await hub.close()
    await until(lambda: news.begun.is_set())
    await hub.clear()
    await hub.click("music", THERE)
    await until(lambda: read.count("click") == 2)
    await asyncio.sleep(0.5)
    assert taken == ["click"]

    await news.finish()
    await hub.opened_in(THERE)
    assert taken == ["click", "close", "click"]
    album = album_of("aa11bb")
    daemon.play(album, playing_of(album, 1, 3))
    view = await hub.until(lambda view: '"playing"' in "".join(view.contents))
    assert view.rooms == (THERE,)


async def test_a_click_made_while_the_closed_window_is_removed_opens_it(
    hub: PrivateHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    removal, taken = Held.removal(monkeypatch), handled(monkeypatch)
    await hub.click("music", HERE)
    await hub.until(lambda view: bool(view.rooms))
    await hub.close()
    await until(lambda: removal.begun.is_set())
    await hub.click("music", THERE)
    await until(lambda: taken == ["click", "close", "click"])
    await removal.finish()
    await hub.opened_in(THERE)


async def test_a_refresh_reaches_the_open_window_in_its_room(
    hub: PrivateHub,
    daemon: PlayerDaemon,
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
) -> None:
    await hub.click("music", HERE)
    await hub.until(lambda view: bool(view.rooms))
    album = album_of("aa11bb")
    daemon.play(album, playing_of(album, 1, 3))
    view = await hub.until(lambda view: '"playing"' in "".join(view.contents))
    assert (view.rooms, len(view.launched)) == ((HERE,), 1)


async def test_a_control_of_the_open_window_works(
    hub: PrivateHub,
    daemon: PlayerDaemon,
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paused = asyncio.Event()

    def pause(_daemon: PlayerDaemon) -> bool:
        paused.set()
        return True

    monkeypatch.setattr(PlayerDaemon, "pause", pause, raising=False)
    album = album_of("aa11bb")
    daemon.play(album, playing_of(album, 1, 3))
    await hub.click("music", HERE)
    await hub.until(lambda view: bool(view.rooms))
    await hub.press("music.transport", "region_selected", "pause")
    await hub.until(lambda view: paused.is_set())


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
        await hub.until(lambda view: '"playing"' in "".join(view.contents))
        await hub.close()
        await hub.until(lambda view: not view.rooms)
    assert None not in built
    assert len(built) > 1
    assert len({id(ends) for ends in built}) == 1


async def test_a_hub_that_ends_beside_an_open_window_gives_the_test_its_error(
    daemon: PlayerDaemon,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    loses_a_cancel = closing(monkeypatch)

    async def fail() -> None:
        async with PrivateHub.running(monkeypatch) as hub, _serving(daemon):
            await hub.click("music", HERE)
            await hub.opened_in(HERE)
            unknown = {"do": "click", "entry": "no entry", "room": HERE}
            try:
                await hub.at_once({"do": "close"}, unknown)
            finally:
                await loses_a_cancel.wait()

    failing = asyncio.create_task(fail())
    await asyncio.wait([failing], timeout=20.0)
    assert failing.done(), "the window still runs"
    with pytest.raises(AssertionError, match="the private Hub ended"):
        await failing
    assert "KeyError: 'no entry'" in capfd.readouterr().err
