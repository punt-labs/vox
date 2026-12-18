"""A Music window the user closed stays closed until the user reopens it.

These run the real subsystem -- ChangeSignal -> MusicPlayer -> LuxScenePublisher and
the LuxSubscription receive leg -- against a fake Hub that keeps what a real one
keeps: which frames are on screen, what was shown and patched, and the menu entry.
Closing the frame is what the user's x button does on the Hub; the state changes
are the ones a playing album makes on its own (play, next track).
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast, final

import pytest
from punt_lux.wire.operations import Ok, OpError, SceneShown

from punt_vox.types_programs.status import ProgramStatus
from punt_vox.voxd.music_player.composition import MusicPlayerSubsystem
from punt_vox.voxd.programs.change_signal import ChangeSignal

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient
    from punt_lux.client.hub_client import CallbackHandler, ConnectHandler, EventHandler
    from punt_lux.wire.operations import RenderRequest, UpdateRequest

    from punt_vox.voxd.music_player.hub_ports import HubListener
    from punt_vox.voxd.programs.album_id import AlbumId
    from punt_vox.voxd.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]

_FRAME = "vox.music"
_SETTLE = 0.1


@final
class _Service:
    """A ProgramSeam double whose status the test moves, as playback would."""

    def __init__(self, status: ProgramStatus, albums: tuple[Album, ...]) -> None:
        self._status = status
        self._albums = albums

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        return self._status

    def set_status(self, status: ProgramStatus) -> None:
        self._status = status

    def catalog_albums(self) -> tuple[Album, ...]:
        return self._albums

    def replay_album(self, album_id: AlbumId) -> None:  # pragma: no cover - unused
        raise NotImplementedError

    def stop(self) -> None:  # pragma: no cover - unused
        raise NotImplementedError

    def advance(self) -> bool:  # pragma: no cover - unused
        raise NotImplementedError

    def prev(self) -> bool:  # pragma: no cover - unused
        raise NotImplementedError

    def pause(self) -> bool:  # pragma: no cover - unused
        raise NotImplementedError

    def resume(self) -> bool:  # pragma: no cover - unused
        raise NotImplementedError


@final
class _Scenes:
    """The Hub's scene verbs: a patch onto a frame that is not there is refused."""

    def __init__(self, hub: _Hub) -> None:
        self._hub = hub

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self._hub.shown.append(request)
        self._hub.on_screen.add(request.scene_id)
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        assert not isinstance(request, OpError)
        if scene_id not in self._hub.on_screen:
            return OpError(code="not_found", reason=f"no scene {scene_id}")
        self._hub.patched.append(request.to_wire())
        return SceneShown(scene_id=scene_id)


@final
class _Callbacks:
    def __init__(self, hub: _Hub) -> None:
        self._hub = hub

    async def register(
        self, callback_id: str, label: str, frame_id: str | None = None
    ) -> Ok | OpError:
        self._hub.menus.append(callback_id)
        return Ok()


@final
class _Client:
    """The LuxClient facade voxd holds, bound to the fake Hub."""

    def __init__(self, hub: _Hub) -> None:
        self.scene = _Scenes(hub)
        self.callback = _Callbacks(hub)


@final
class _Listener:
    """One hub connection: each handshake fires on_connect, then it idles."""

    def __init__(self, hub: _Hub, on_connect: ConnectHandler) -> None:
        self._hub = hub
        self._on_connect = on_connect

    def subscribe(self, *topics: str) -> None:
        _ = topics

    async def listen(self) -> None:
        while True:
            result = self._on_connect()
            if result is not None:
                await result
            await self._hub.dropped.wait()
            self._hub.dropped.clear()

    def stop(self) -> None:  # pragma: no cover - the test cancels instead
        self._hub.dropped.set()


@final
class _Hub:
    """The Hub as voxd sees it: frames on screen, what reached them, the menu."""

    def __init__(self) -> None:
        self.on_screen: set[str] = set()
        self.shown: list[RenderRequest] = []
        self.patched: list[list[dict[str, object]]] = []
        self.menus: list[str] = []
        self.dropped = asyncio.Event()
        self.on_callback: CallbackHandler | None = None

    def client(self) -> LuxClient:
        return cast("LuxClient", _Client(self))

    def hub(
        self,
        on_event: EventHandler,
        on_callback: CallbackHandler,
        on_connect: ConnectHandler,
    ) -> HubListener:
        _ = on_event
        self.on_callback = on_callback
        return _Listener(self, on_connect)

    async def press_close(self, frame_id: str) -> None:
        """Press the frame's x button: the Hub removes the frame's content."""
        self.on_screen.discard(frame_id)

    async def click_menu(self, callback_id: str) -> None:
        assert self.on_callback is not None
        await self.on_callback(callback_id)

    def reconnect(self) -> None:
        """Drop the listen leg; it reconnects and handshakes again."""
        self.dropped.set()


async def _running(
    album_of: AlbumFactory,
) -> tuple[_Hub, _Service, ChangeSignal, asyncio.Task[None]]:
    album = album_of("aa11bb", name="Mix", on_disk=0)
    service = _Service(ProgramStatus.idle(), (album,))
    changes = ChangeSignal()
    hub = _Hub()
    subsystem = MusicPlayerSubsystem(service, changes, hub)
    task = asyncio.create_task(subsystem.run())
    await asyncio.sleep(_SETTLE)
    return hub, service, changes, task


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.xfail(strict=True, reason="PL-2140: a refused patch reinstalls")
async def test_a_closed_music_window_stays_closed_when_the_track_changes(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    hub, service, changes, task = await _running(album_of)
    album = service.catalog_albums()[0]
    await hub.press_close(_FRAME)
    await asyncio.sleep(_SETTLE)

    service.set_status(playing_of(album, 1, 3))
    changes.emit()
    await asyncio.sleep(_SETTLE)
    service.set_status(playing_of(album, 2, 3))
    changes.emit()
    await asyncio.sleep(_SETTLE)
    await _stop(task)

    assert _FRAME not in hub.on_screen
