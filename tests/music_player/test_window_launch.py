"""The Room of a Music menu click reaches the scene that opens the window.

The Hub gives each menu click a launch, and the first scene that carries it opens the
window in the Room of the click. The listener hears the click, but the publisher's own
task sends the scene, so the launch has to travel with the scene from one to the other.
Lux is a fake here; the launch is the real one, spent the way Lux's client spends it.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, cast, final

from _lux_display_fake import FakeDisplay, NothingPainted
from _playback_doubles import UnusedPlaybackControls
from _waiting import until
from punt_lux.client.window_launch import WindowLaunch
from punt_lux.wire.operations import Ok, OpError, SceneShown

from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.music_player.composition import MusicPlayerSubsystem
from punt_vox.daemon.programs.change_signal import ChangeSignal

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from punt_lux.client import LuxClient
    from punt_lux.client.end_server import EndServer
    from punt_lux.client.hub_client import CallbackHandler, ConnectHandler, EventHandler
    from punt_lux.wire.operations import RenderRequest, UpdateRequest

    from punt_vox.daemon.music_player.command_ports import ProgramSeam
    from punt_vox.daemon.programs.catalog import Album


@final
class _Silence(UnusedPlaybackControls):
    """A daemon with no albums that plays nothing."""

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        return ProgramStatus.idle()

    def catalog_albums(self) -> tuple[Album, ...]:
        return ()


@final
class _Lux(NothingPainted):
    """The Hub and its clients; notes the launch that each scene carries."""

    def __init__(self) -> None:
        self.scene = self
        self.callback = self
        self.display = FakeDisplay()
        self.shown: list[str] = []  # the launch of each whole scene, "" for none
        self.changes = ChangeSignal()
        self._on_callback: CallbackHandler | None = None
        self._on_connect: ConnectHandler | None = None

    def serving(self, ends: EndServer) -> _Lux:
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

    async def show(self, request: RenderRequest) -> SceneShown:
        headers = WindowLaunch.current().headers({})
        self.shown.append(headers.get("X-Lux-Launch", ""))
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown:
        return SceneShown(scene_id=scene_id)

    async def click(self, launch: str) -> None:
        """Click Music in the menu, in the Room that ``launch`` stands for."""
        assert self._on_callback is not None
        with WindowLaunch(launch).serving():
            if (answer := self._on_callback("music")) is not None:
                await answer

    @contextlib.asynccontextmanager
    async def voxd(self) -> AsyncGenerator[None]:
        """Run the real player, publisher and listener against this Lux."""
        service = cast("ProgramSeam", _Silence())
        music = asyncio.create_task(
            MusicPlayerSubsystem(service, self.changes, self).run()
        )
        try:
            await until(lambda: self._on_callback is not None)
            yield
        finally:
            music.cancel()
            await asyncio.gather(music, return_exceptions=True)


async def test_a_music_click_opens_the_window_in_the_room_of_the_click() -> None:
    lux = _Lux()
    async with lux.voxd():
        await lux.click("here")
        await until(lambda: bool(lux.shown))
    assert lux.shown == ["here"]
