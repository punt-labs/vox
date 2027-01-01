"""The Room of a Music menu click reaches the scene that opens the window.

The Hub gives each menu click a launch, and the first scene that carries it opens the
window in the Room of the click. The listener hears the click, but the publisher's own
task sends the scene, so the launch has to travel with the scene from one to the other.
Lux is a fake here; the launch is the real one, spent the way Lux's client spends it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, cast, final

import pytest
from _lux_display_fake import FakeDisplay, NothingPainted
from _waiting import running, until
from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.client.window_launch import WindowLaunch
from punt_lux.wire.model.frame_generation import FrameGeneration
from punt_lux.wire.operations import Ok, OpError, SceneShown

from punt_vox.daemon.music_player import lux_scene_publisher
from punt_vox.daemon.music_player.composition import MusicPlayerSubsystem

from .player_daemon import PlayerDaemon

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from punt_lux.client import LuxClient
    from punt_lux.client.end_server import EndServer
    from punt_lux.client.hub_client import CallbackHandler, ConnectHandler, EventHandler
    from punt_lux.wire.operations import RenderRequest, UpdateRequest

    from punt_vox.core.types.programs.status import ProgramStatus
    from punt_vox.daemon.music_player.command_ports import ProgramSeam
    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]


@final
class _Lux(NothingPainted):
    """The Hub and its clients; notes the launch that each scene carries."""

    def __init__(self) -> None:
        self.scene = self
        self.frame = self
        self.callback = self
        self.display = FakeDisplay()
        self.shown: list[str] = []  # the launch of each whole scene, "" for none
        self.has_window = False
        self.patched: list[bool] = []  # whether each patch was sent under a launch
        self.down = False
        self.refused = ""  # the launch lux says no to
        self.answers = asyncio.Event()  # clear to keep every scene waiting
        self.answers.set()
        self.daemon = PlayerDaemon()
        self._ends: EndServer | None = None
        self._on_callback: CallbackHandler | None = None
        self._on_connect: ConnectHandler | None = None

    def serving(self, ends: EndServer) -> _Lux:
        self._ends = ends
        return self

    def client(self) -> LuxClient:
        return cast("LuxClient", self)

    def hub(
        self,
        on_event: EventHandler,
        on_callback: CallbackHandler,
        on_connect: ConnectHandler,
    ) -> _Lux:
        self._on_callback, self._on_connect = on_callback, on_connect
        return self

    def subscribe(self, *topics: str) -> None: ...

    def stop(self) -> None: ...

    async def listen(self) -> None:
        await asyncio.Event().wait()

    async def register(
        self, callback_id: str, label: str, frame_id: str | None = None
    ) -> Ok:
        return Ok()

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        launch = WindowLaunch.current().headers({}).get("X-Lux-Launch", "")
        self.shown.append(launch)
        await self._answered()
        if launch and launch == self.refused:
            return OpError(code="rejected", reason="Room access unavailable")
        self.has_window = True
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        self.patched.append(bool(WindowLaunch.current()))
        await self._answered()
        if not self.has_window:
            return OpError(code="not_found", reason="no such scene")
        return SceneShown(scene_id=scene_id)

    async def remove(self, frame_id: str) -> Ok:
        self.has_window = False
        return Ok()

    async def _answered(self) -> None:
        await self.answers.wait()
        if self.down:
            raise HubUnavailableError("luxd is not running")

    async def click(self, launch: str) -> None:
        """Click Music in the menu, in the Room that ``launch`` stands for."""
        assert self._on_callback is not None
        with WindowLaunch(launch).serving():
            if (answer := self._on_callback("music")) is not None:
                await answer

    async def open(self, launch: str) -> None:
        """Click Music and wait for the window."""
        await self.click(launch)
        await until(lambda: self.has_window)

    async def close(self) -> None:
        """Click the close button of the window, which the Hub relays to its owner."""
        assert self._ends is not None
        generation = FrameGeneration(boot="b", serial=1).model_dump()
        await self._ends.serve_request(
            "frame", "end", {"frame_id": "vox.music", "generation": generation}
        )

    async def reconnect(self) -> None:
        """Shake hands again, as the listener does when luxd is back."""
        assert self._on_connect is not None
        if (answer := self._on_connect()) is not None:
            await answer

    @contextlib.asynccontextmanager
    async def voxd(self) -> AsyncGenerator[None]:
        """Run the real player, publisher and listener against this Lux."""
        service = cast("ProgramSeam", self.daemon)
        music = MusicPlayerSubsystem(service, self.daemon.changes, self)
        async with running(music.run()):
            await until(lambda: self._on_callback is not None)
            yield
        # A whole scene follows some patches, and would spend a launch left over.
        assert not any(self.patched), "a refresh was sent under a click's launch"


async def test_a_music_click_opens_the_window_in_the_room_of_the_click() -> None:
    lux = _Lux()
    async with lux.voxd():
        await lux.click("here")
        await until(lambda: bool(lux.shown))
    assert lux.shown == ["here"]


async def test_a_click_on_an_open_window_carries_its_own_launch() -> None:
    lux = _Lux()
    async with lux.voxd():
        await lux.open("here")
        await lux.click("there")
        await until(lambda: len(lux.shown) == 2)
    assert lux.shown == ["here", "there"]


async def test_a_whole_scene_nobody_asked_for_carries_no_launch(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    lux = _Lux()
    async with lux.voxd():
        await lux.open("here")
        album = album_of("aa11bb", on_disk=0)
        lux.daemon.play(album, playing_of(album, 1, 3))
        await until(lambda: len(lux.shown) == 2)
    assert lux.shown == ["here", ""]


async def test_the_scene_of_a_waiting_click_takes_the_newest_launch(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # Two clicks and a change wait behind a scene that lux is slow to answer. One
    # scene goes out for all three, to the Room of the second click.
    lux = _Lux()
    async with lux.voxd():
        lux.answers.clear()
        await lux.click("first")
        await until(lambda: lux.shown == ["first"])
        await lux.click("second")
        await lux.click("third")
        album = album_of("aa11bb", on_disk=0)
        lux.daemon.play(album, playing_of(album, 1, 3))
        lux.answers.set()
        await until(lambda: len(lux.shown) > 1)
    assert lux.shown == ["first", "third"]


async def test_a_click_made_while_the_look_is_asked_for_gives_the_launch() -> None:
    # The first click waits until Lux tells the size of the user's text.
    lux = _Lux()
    async with lux.voxd():
        lux.display.answers.clear()
        await lux.click("first")
        await until(lambda: lux.display.asked == 1)
        await lux.click("second")
        lux.display.answers.set()
        await until(lambda: bool(lux.shown))
        await asyncio.sleep(0.3)
    assert lux.shown == ["second"]


async def test_a_close_drops_the_launch_of_the_click_it_withdraws() -> None:
    lux = _Lux()
    async with lux.voxd():
        lux.answers.clear()
        await lux.click("first")
        await until(lambda: lux.shown == ["first"])
        await lux.click("withdrawn")
        closing = asyncio.create_task(lux.close())
        await asyncio.sleep(0.05)
        lux.answers.set()
        await closing
        lux.daemon.changes.emit()
        await asyncio.sleep(0.1)
        assert (lux.shown, lux.has_window) == (["first"], False)

        await lux.open("next")
    assert lux.shown == ["first", "next"]


async def test_a_close_does_not_withdraw_the_click_right_behind_it() -> None:
    # Lux's listener starts a task for the close and goes straight on to the click.
    lux = _Lux()
    async with lux.voxd():
        await lux.open("first")
        closing = asyncio.create_task(lux.close())
        await lux.click("second")
        await closing
        await until(lambda: lux.shown == ["first", "second"])
        assert lux.has_window


async def test_only_the_next_click_opens_a_window_whose_opening_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.02)
    lux = _Lux()
    lux.down = True
    async with lux.voxd():
        await lux.click("here")
        await until(lambda: lux.shown == ["here"])
        lux.down = False
        await until(lambda: bool(lux.patched))  # the retry asks for the window first
        await asyncio.sleep(0.1)
        assert (lux.shown, lux.has_window) == (["here"], False)

        await lux.open("there")
    assert lux.shown == ["here", "there"]


@pytest.mark.parametrize("delay", [0.02, 30.0], ids=["retry", "reconnect"])
async def test_a_scene_sent_again_carries_no_launch(
    delay: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The second click finds the window open, and lux does not answer it. Its scene
    # goes out again after the delay, or at once when the connection returns.
    monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", delay)
    lux = _Lux()
    async with lux.voxd():
        await lux.open("here")
        lux.answers.clear()
        lux.down = True
        await lux.click("there")
        await until(lambda: lux.shown == ["here", "there"])
        lux.answers.set()
        await asyncio.sleep(0.01)
        lux.down = False
        if delay > 1:
            await lux.reconnect()
        await until(lambda: len(lux.shown) == 3)
    assert lux.shown == ["here", "there", ""]


def _said(caplog: pytest.LogCaptureFixture, part: str) -> list[tuple[int, str]]:
    """Return the level and the text of each line of the log that has ``part``."""
    return [(r.levelno, r.message) for r in caplog.records if part in r.message]


async def test_a_second_click_lux_refuses_leaves_the_window_where_it_opened(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The second click arrives while the first is opening the window.
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.02)
    lux = _Lux()
    lux.refused = "there"
    async with lux.voxd():
        lux.answers.clear()
        await lux.click("here")
        await until(lambda: lux.shown == ["here"])
        await lux.click("there")
        lux.answers.set()
        await until(lambda: len(lux.shown) == 3)
        await asyncio.sleep(0.1)
    assert (lux.shown, lux.has_window) == (["here", "there", ""], True)
    [(level, line)] = _said(caplog, "rejected: Room access unavailable")
    assert level == logging.INFO
    assert "a menu click was refused" in line
    assert "asking Lux whether the window is open" in line


async def test_a_refused_click_with_no_window_is_an_error_that_says_so(
    caplog: pytest.LogCaptureFixture,
) -> None:
    lux = _Lux()
    lux.refused = "here"
    async with lux.voxd():
        await lux.click("here")
        await until(lambda: bool(_said(caplog, "rejected: Room access unavailable")))
        await asyncio.sleep(0.05)
    assert (lux.shown, lux.has_window) == (["here"], False)
    [(level, line)] = _said(caplog, "rejected: Room access unavailable")
    assert level == logging.ERROR
    assert "a menu click was refused" in line
    assert "the window did not open" in line


async def test_a_refused_click_after_an_opening_without_answer_asks_for_the_window(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Nobody knows whether the first click opened the window, so the log must not say
    # that it is open. The next scene asks lux, which has no window.
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 30.0)
    lux = _Lux()
    lux.refused, lux.down = "there", True
    async with lux.voxd():
        await lux.click("here")
        await until(lambda: bool(_said(caplog, "luxd unavailable")))
        lux.down = False
        await lux.click("there")
        await until(lambda: bool(_said(caplog, "a menu click was refused")))
        [(level, line)] = _said(caplog, "a menu click was refused")
        assert level == logging.INFO
        assert "asking Lux whether the window is open" in line

        await lux.reconnect()
        await until(lambda: bool(_said(caplog, "window closed until the user opens")))
        [(level, line)] = _said(caplog, "window closed until the user opens")
        assert level == logging.WARNING
        assert "not_found" in line
    assert (lux.shown, lux.has_window) == (["here", "there"], False)
