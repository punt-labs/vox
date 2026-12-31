"""A Music window the user closed stays closed until the user reopens it.

These run the real subsystem -- ChangeSignal -> MusicPlayer -> LuxScenePublisher and
the LuxSubscription receive leg -- against a fake Hub that keeps what a real one
keeps: which frames are on screen, what was shown and patched, and the menu entry.
Closing the frame is what the user's x button does on the Hub; the state changes
are the ones a playing album makes on its own (play, next track). The Music
frame is owner-ended, so the fake Hub relays the close to voxd's end server while
voxd is connected, and owes it to voxd's next handshake while voxd is away.

Only the user decides whether the window is on screen: it opens on the Music menu
click and on nothing else -- not voxd starting, not a reconnect, not a lux restart.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast, final

from _lux_display_fake import FakeDisplay, NothingPainted
from _playback_doubles import UnusedPlaybackControls
from _waiting import until
from punt_lux.wire.model.frame_generation import FrameGeneration
from punt_lux.wire.operations import Ok, OpError, SceneShown

from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.music_player.composition import MusicPlayerSubsystem
from punt_vox.daemon.programs.change_signal import ChangeSignal

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient
    from punt_lux.client.end_server import EndServer
    from punt_lux.client.hub_client import CallbackHandler, ConnectHandler, EventHandler
    from punt_lux.wire.operations import RenderRequest, UpdateRequest

    from punt_vox.daemon.music_player.hub_ports import HubListener
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]

_FRAME = "vox.music"
_SETTLE = 0.1


@final
class _Service(UnusedPlaybackControls):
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

    def replay_album(
        self, album_id: AlbumId, track: object = None
    ) -> None:  # pragma: no cover - unused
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
class _Scenes(NothingPainted):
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
class _Frames:
    """The Hub's frame verbs: the owner removes the content of a frame it ended."""

    def __init__(self, hub: _Hub) -> None:
        self._hub = hub

    async def remove(self, frame_id: str) -> Ok | OpError:
        if frame_id not in self._hub.on_screen:
            return OpError(code="not_found", reason=f"no frame {frame_id}")
        self._hub.on_screen.discard(frame_id)
        return Ok()


@final
class _Client:
    """The LuxClient facade voxd holds, bound to the fake Hub."""

    def __init__(self, hub: _Hub) -> None:
        self.scene = _Scenes(hub)
        self.display = FakeDisplay()
        self.callback = _Callbacks(hub)
        self.frame = _Frames(hub)


@final
class _Acks:
    """The listen leg's socket, as the end server acknowledges an owed end on it."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, message: str) -> None:
        self.sent.append(message)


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
            await self._hub.deliver_owed_ends()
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
        self.ends: EndServer | None = None
        self.owed: list[str] = []
        self._serial = 0

    def serving(self, ends: EndServer) -> _Hub:
        self.ends = ends
        return self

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

    def _generation(self) -> FrameGeneration:
        self._serial += 1
        return FrameGeneration(boot="hub-boot", serial=self._serial)

    async def press_close(self, frame_id: str) -> None:
        """Press the frame's x button: the Hub asks the connected owner to end it."""
        assert self.ends is not None, "the Music frame must be owner-ended"
        payload = {"frame_id": frame_id, "generation": self._generation().model_dump()}
        await self.ends.serve_request("frame", "end", payload)

    def press_close_while_away(self, frame_id: str) -> None:
        """Press x while voxd is away: the Hub removes it and owes voxd the end."""
        self.on_screen.discard(frame_id)
        self.owed.append(frame_id)

    async def deliver_owed_ends(self) -> None:
        """Run each owed end through the owner's end server, before on_connect."""
        if self.ends is None:
            return
        self.ends.bind(_Acks())
        while self.owed:
            await self.ends.handle(self.owed.pop(0), self._generation())

    def restart(self) -> None:
        """Restart the Hub: every scene is gone, and the listen leg reconnects."""
        self.on_screen.clear()
        self.reconnect()

    async def click_menu(self, callback_id: str) -> None:
        assert self.on_callback is not None
        # A callback handler may answer synchronously or with an awaitable.
        if (answer := self.on_callback(callback_id)) is not None:
            await answer

    def reconnect(self) -> None:
        """Drop the listen leg; it reconnects and handshakes again."""
        self.dropped.set()


async def _running(
    album_of: AlbumFactory,
) -> tuple[_Hub, _Service, ChangeSignal, asyncio.Task[None]]:
    """Start voxd's music subsystem against the Hub; the user opens the window."""
    album = album_of("aa11bb", name="Mix", on_disk=0)
    service = _Service(ProgramStatus.idle(), (album,))
    changes = ChangeSignal()
    hub = _Hub()
    subsystem = MusicPlayerSubsystem(service, changes, hub)
    task = asyncio.create_task(subsystem.run())
    await until(lambda: bool(hub.menus))
    await _open(hub)
    return hub, service, changes, task


async def _open(hub: _Hub) -> None:
    """Click the menu entry and wait for the window, which waits for lux."""
    await hub.click_menu("music")
    await until(lambda: _FRAME in hub.on_screen)


async def _reconnected(hub: _Hub, drop: Callable[[], None]) -> None:
    """Drop the connection and wait until voxd has registered its menu again."""
    before = len(hub.menus)
    drop()
    await until(lambda: len(hub.menus) > before)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def _play_two_tracks(
    service: _Service, changes: ChangeSignal, playing_of: PlayingFactory
) -> None:
    """Move playback to track 1, then track 2, as a playing album does."""
    album = service.catalog_albums()[0]
    for track in (1, 2):
        service.set_status(playing_of(album, track, 3))
        changes.emit()
        await asyncio.sleep(_SETTLE)


async def _follow_two_tracks(
    hub: _Hub, service: _Service, changes: ChangeSignal, playing_of: PlayingFactory
) -> None:
    """Move playback on as above, and wait for the patches of an open window.

    The first track sends the check for the window and the tab once the parts are
    read, the next track one patch.
    """
    album, before = service.catalog_albums()[0], len(hub.patched)
    service.set_status(playing_of(album, 1, 3))
    changes.emit()
    await until(lambda: len(hub.patched) >= before + 2)
    service.set_status(playing_of(album, 2, 3))
    changes.emit()
    await until(lambda: len(hub.patched) >= before + 3)
    # Nothing is to follow them.
    await asyncio.sleep(_SETTLE)


async def test_a_closed_music_window_stays_closed_when_the_track_changes(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    hub, service, changes, task = await _running(album_of)
    await hub.press_close(_FRAME)
    await asyncio.sleep(_SETTLE)

    await _play_two_tracks(service, changes, playing_of)
    await _stop(task)

    assert _FRAME not in hub.on_screen


async def test_a_closed_music_window_is_never_shown_again_by_a_change(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    hub, service, changes, task = await _running(album_of)
    await hub.press_close(_FRAME)
    await asyncio.sleep(_SETTLE)
    shown_before = len(hub.shown)

    await _play_two_tracks(service, changes, playing_of)
    await _stop(task)

    assert len(hub.shown) == shown_before


async def test_the_music_menu_reopens_a_closed_window(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    hub, service, changes, task = await _running(album_of)
    await hub.press_close(_FRAME)
    await asyncio.sleep(_SETTLE)
    await _play_two_tracks(service, changes, playing_of)

    await _open(hub)
    await _stop(task)

    assert _FRAME in hub.on_screen


async def test_the_reopened_window_shows_the_current_track(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    hub, service, changes, task = await _running(album_of)
    await hub.press_close(_FRAME)
    await asyncio.sleep(_SETTLE)
    await _play_two_tracks(service, changes, playing_of)

    await _open(hub)
    await _stop(task)

    # Closed while idle, reopened while track 2 plays: the click shows the
    # state current at the click, not the state the window was closed on.
    assert hub.shown[-1].elements != hub.shown[0].elements


async def test_a_reopened_window_follows_the_track_again(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    hub, service, changes, task = await _running(album_of)
    await hub.press_close(_FRAME)
    await asyncio.sleep(_SETTLE)
    await _open(hub)
    patched_before = len(hub.patched)

    await _follow_two_tracks(hub, service, changes, playing_of)
    await _stop(task)

    assert len(hub.patched) == patched_before + 3


async def test_voxd_starting_does_not_open_the_window(album_of: AlbumFactory) -> None:
    album = album_of("aa11bb", name="Mix", on_disk=0)
    hub = _Hub()
    subsystem = MusicPlayerSubsystem(
        _Service(ProgramStatus.idle(), (album,)), ChangeSignal(), hub
    )
    task = asyncio.create_task(subsystem.run())
    await until(lambda: bool(hub.menus))
    await asyncio.sleep(_SETTLE)
    await _stop(task)

    assert (hub.shown, hub.menus) == ([], ["music"])


async def test_a_hub_reconnect_re_registers_the_menu(album_of: AlbumFactory) -> None:
    hub, _, _, task = await _running(album_of)

    await _reconnected(hub, hub.reconnect)
    await asyncio.sleep(_SETTLE)
    await _stop(task)

    assert hub.menus == ["music", "music"]


async def test_a_hub_reconnect_installs_nothing(album_of: AlbumFactory) -> None:
    hub, _, _, task = await _running(album_of)
    shown_before = len(hub.shown)

    await _reconnected(hub, hub.reconnect)
    await asyncio.sleep(_SETTLE)
    await _stop(task)

    assert len(hub.shown) == shown_before


async def test_a_hub_reconnect_does_not_reopen_a_closed_window(
    album_of: AlbumFactory,
) -> None:
    hub, _, _, task = await _running(album_of)
    await hub.press_close(_FRAME)
    await asyncio.sleep(_SETTLE)

    await _reconnected(hub, hub.reconnect)
    await asyncio.sleep(_SETTLE)
    await _stop(task)

    assert _FRAME not in hub.on_screen


async def test_a_lux_restart_does_not_reopen_the_window_on_a_change(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # lux restarting takes the open window with it; the next change's patch is
    # refused, and the refusal closes the window instead of installing it.
    hub, service, changes, task = await _running(album_of)
    shown_before = len(hub.shown)

    await _reconnected(hub, hub.restart)
    await asyncio.sleep(_SETTLE)
    await _play_two_tracks(service, changes, playing_of)
    await _stop(task)

    assert (len(hub.shown), _FRAME in hub.on_screen) == (shown_before, False)


async def test_the_menu_reopens_the_window_after_a_lux_restart(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    hub, service, changes, task = await _running(album_of)
    await _reconnected(hub, hub.restart)
    await asyncio.sleep(_SETTLE)
    await _play_two_tracks(service, changes, playing_of)

    await _open(hub)
    await _stop(task)

    assert _FRAME in hub.on_screen


async def test_an_end_owed_while_voxd_was_away_keeps_the_window_closed(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    hub, service, changes, task = await _running(album_of)
    hub.press_close_while_away(_FRAME)

    await _reconnected(hub, hub.reconnect)
    await asyncio.sleep(_SETTLE)
    await _play_two_tracks(service, changes, playing_of)
    await _stop(task)

    assert (_FRAME in hub.on_screen, len(hub.patched)) == (False, 0)


async def test_finding_18_only_the_start_of_playback_sends_an_open_window_a_scene(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # A docked window is an open frame the display has minimized: voxd never
    # learns of it. The start of playback adds a tab, which takes a whole scene,
    # sent only after a patch has shown that the window is there; every track
    # change after it is a patch.
    hub, service, changes, task = await _running(album_of)
    shown_before = len(hub.shown)

    await _follow_two_tracks(hub, service, changes, playing_of)
    await _stop(task)

    assert (len(hub.shown), len(hub.patched)) == (shown_before + 1, 3)
