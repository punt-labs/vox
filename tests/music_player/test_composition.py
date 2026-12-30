"""Integration tests for MusicPlayerSubsystem: subscribe, menu, click, re-push.

These wire the real ChangeSignal -> MusicPlayer -> LuxScenePublisher chain and prove
the mandatory non-blocking property: emitting a change (as the control channel or
catalog would, on the single-writer) returns at once even when lux is slow. The
receive leg runs alongside with a fake hub listener that fires on_connect on its
handshake, so the menu registration rides that hook (as it does in production) and
the subsystem drives both legs as one task without a running luxd. The window is
the user's: nothing shows until the test clicks the Music menu entry.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, cast, final
from unittest.mock import MagicMock

import pytest
from _lux_display_fake import FakeDisplay, NothingPainted
from _playback_doubles import UnusedPlaybackControls
from _waiting import until
from punt_lux.wire.operations import Ok, OpError, SceneShown

from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon import music_player
from punt_vox.daemon.music_player import composition
from punt_vox.daemon.music_player.composition import MusicPlayerSubsystem
from punt_vox.daemon.music_player.player import MusicPlayer
from punt_vox.daemon.programs.change_signal import ChangeSignal

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient
    from punt_lux.client.end_server import EndServer
    from punt_lux.client.hub_client import CallbackHandler, ConnectHandler, EventHandler
    from punt_lux.wire.operations import RenderRequest, UpdateRequest

    from punt_vox.daemon.music_player.hub_ports import HubListener
    from punt_vox.daemon.music_player.lux_scene_publisher import LuxScenePublisher
    from punt_vox.daemon.music_player.lux_subscription import LuxSubscription
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]


@final
class _FakeService(UnusedPlaybackControls):
    """A ProgramSeam double: fixed status/catalog plus recorded commands."""

    def __init__(self, status: ProgramStatus, albums: tuple[Album, ...]) -> None:
        self._status = status
        self._albums = albums
        self.played: list[AlbumId] = []

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        return self._status

    def set_status(self, status: ProgramStatus) -> None:
        """Move the daemon's state, as playback advancing a track would."""
        self._status = status

    def catalog_albums(self) -> tuple[Album, ...]:
        return self._albums

    def replay_album(self, album_id: AlbumId, track: object = None) -> None:
        self.played.append(album_id)

    def advance(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError

    def prev(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError

    def pause(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError

    def resume(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError


@final
class _FlakyService(UnusedPlaybackControls):
    """Raise on the first projection, then succeed -- a bad status/catalog read."""

    def __init__(self, status: ProgramStatus, albums: tuple[Album, ...]) -> None:
        self._status = status
        self._albums = albums
        self._calls = 0

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        return self._status

    def catalog_albums(self) -> tuple[Album, ...]:
        self._calls += 1
        if self._calls == 1:
            msg = "catalog read failed at startup"
            raise RuntimeError(msg)
        return self._albums

    def replay_album(
        self, album_id: AlbumId, track: object = None
    ) -> None:  # pragma: no cover - unused here
        raise NotImplementedError

    def advance(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError

    def prev(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError

    def pause(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError

    def resume(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError


@final
class _FakeSceneAccessor(NothingPainted):
    def __init__(self, outer: _FakeClient) -> None:
        self._outer = outer

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self._outer.rendered.append(request)
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        assert not isinstance(request, OpError)
        self._outer.patched.append(request.to_wire())
        return SceneShown(scene_id=scene_id)


@final
class _FakeCallbackAccessor:
    def __init__(self, outer: _FakeClient) -> None:
        self._outer = outer

    async def register(
        self, callback_id: str, label: str, frame_id: str | None = None
    ) -> Ok | OpError:
        self._outer.menus.append((callback_id, label, frame_id))
        return Ok()


@final
class _FakeClient:
    """A LuxClient stand-in: records rendered scenes and menu registrations."""

    def __init__(self) -> None:
        self.rendered: list[RenderRequest] = []
        self.patched: list[list[dict[str, object]]] = []
        self.menus: list[tuple[str, str, str | None]] = []
        self.scene = _FakeSceneAccessor(self)
        self.display = FakeDisplay()
        self.callback = _FakeCallbackAccessor(self)


@final
class _BlockingSceneAccessor(NothingPainted):
    """Take a scene and never answer."""

    def __init__(self) -> None:
        self.shows = 0

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self.shows += 1
        await asyncio.Event().wait()
        return SceneShown(scene_id=request.scene_id)


@final
class _BlockingCallbackAccessor:
    async def register(
        self, callback_id: str, label: str, frame_id: str | None = None
    ) -> Ok | OpError:
        return Ok()


@final
class _BlockingClient:
    """A LuxClient stand-in whose show blocks, to prove the writer never waits."""

    def __init__(self) -> None:
        self.scene = _BlockingSceneAccessor()
        self.display = FakeDisplay()
        self.callback = _BlockingCallbackAccessor()


@final
class _FakeHubListener:
    """A HubListener double: fires on_connect once (a handshake), then blocks.

    Firing on_connect models the real client's per-handshake setup: it is what the
    initial menu registration and initial scene push now ride, so the fake must fire
    it for the subsystem to paint its first scene.
    """

    def __init__(self, on_connect: ConnectHandler) -> None:
        self.subscribed: tuple[str, ...] = ()
        self._on_connect = on_connect
        self._stopped = asyncio.Event()

    def subscribe(self, *topics: str) -> None:
        self.subscribed = self.subscribed + topics

    async def listen(self) -> None:
        result = self._on_connect()  # the handshake fires the app's on_connect
        if result is not None:
            await result
        await self._stopped.wait()

    def stop(self) -> None:
        self._stopped.set()


def _as_client(fake: object) -> LuxClient:
    return cast("LuxClient", fake)


@final
class _FakeClients:
    """A LuxClientFactory double handing out one facade and one hub listener."""

    def __init__(self, client: _FakeClient | _BlockingClient) -> None:
        self._client = client
        self.hub_calls = 0
        self._on_callback: CallbackHandler | None = None

    def serving(self, ends: EndServer) -> _FakeClients:
        _ = ends
        return self

    async def click_music(self) -> None:
        """Click the Music menu entry, as the user does to open the window."""
        assert self._on_callback is not None
        # A callback handler may answer synchronously or with an awaitable.
        if (answer := self._on_callback("music")) is not None:
            await answer

    def client(self) -> LuxClient:
        return _as_client(self._client)

    def hub(
        self,
        on_event: EventHandler,
        on_callback: CallbackHandler,
        on_connect: ConnectHandler,
    ) -> HubListener:
        self.hub_calls += 1
        self._on_callback = on_callback
        return _FakeHubListener(on_connect)


@final
class _CollapsingLeg:
    """A leg that raises once (escaping its own guard), then blocks on re-run.

    The per-leg guards make a fatal escape unreachable in practice; this double
    simulates that defensive case to exercise the subsystem's restart loop. It
    raises on the first ``run`` and blocks on the second so the restart settles.
    """

    def __init__(self) -> None:
        self.runs = 0
        self._blocked = asyncio.Event()

    async def run(self) -> None:
        self.runs += 1
        if self.runs == 1:
            msg = "leg collapsed fatally"
            raise RuntimeError(msg)
        await self._blocked.wait()


@final
class _BlockingLeg:
    """A leg that records each run and blocks until the task is cancelled."""

    def __init__(self) -> None:
        self.runs = 0
        self._blocked = asyncio.Event()

    async def run(self) -> None:
        self.runs += 1
        await self._blocked.wait()


def _inject_legs(
    sub: MusicPlayerSubsystem,
    publisher: _CollapsingLeg | _BlockingLeg,
    subscription: _CollapsingLeg | _BlockingLeg,
) -> None:
    """Replace the subsystem's two legs with test doubles to drive the run loop."""
    sub._publisher = cast("LuxScenePublisher", publisher)
    sub._subscription = cast("LuxSubscription", subscription)


# Long enough, on a machine that keeps up, for something unwanted to show itself.
_SETTLE_SECONDS = 0.1


async def _run(
    sub: MusicPlayerSubsystem, started: Callable[[], bool]
) -> asyncio.Task[None]:
    """Run the subsystem in the background, and return once ``started()`` holds."""
    task = asyncio.create_task(sub.run())
    await until(started)
    return task


async def _settled(done: Callable[[], bool]) -> None:
    """Wait until ``done()`` holds, then a little for anything beyond it."""
    await until(done)
    await asyncio.sleep(_SETTLE_SECONDS)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_run_registers_the_menu_and_shows_nothing(
    album_of: AlbumFactory,
) -> None:
    # voxd starting puts the Music entry in the menu and no window on screen:
    # only the user opens the window.
    service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb", on_disk=0),))
    client = _FakeClient()
    sub = MusicPlayerSubsystem(service, ChangeSignal(), _FakeClients(client))

    task = await _run(sub, lambda: bool(client.menus))
    await asyncio.sleep(_SETTLE_SECONDS)
    await _stop(task)

    assert (client.menus, client.rendered) == ([("music", "Music", "vox.music")], [])


async def test_a_click_installs_the_scene_then_a_change_patches_it(
    album_of: AlbumFactory,
    playing_of: PlayingFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # End to end through the real subsystem: the menu click installs the scene,
    # and a subsequent state change writes onto the installed tree instead of
    # re-installing it -- which is what keeps the frame where the user left it.
    album = album_of("aa11bb", name="Mix", on_disk=0)
    service = _FakeService(ProgramStatus.idle(), (album,))
    changes = ChangeSignal()
    client = _FakeClient()
    clients = _FakeClients(client)
    sub = MusicPlayerSubsystem(service, changes, clients)

    with caplog.at_level(logging.INFO):
        task = await _run(sub, lambda: bool(client.menus))
        await clients.click_music()
        await _settled(lambda: len(client.rendered) >= 1)
        assert len(client.rendered) == 1  # the clicked vox.music scene

        service.set_status(playing_of(album, 1, 3))
        changes.emit()  # a state change, as the control channel / catalog fires it
        await _settled(lambda: len(client.rendered) >= 2 and len(client.patched) >= 2)
        assert len(client.rendered) == 2  # playback adds the Playing tab
        # The patch that asks for the window, and the tab once the parts are read.
        assert len(client.patched) == 2

        service.set_status(playing_of(album, 2, 3))
        changes.emit()
        await _settled(lambda: len(client.patched) >= 3)
        assert len(client.rendered) == 2  # NOT re-installed

        await _stop(task)
    assert all(r.scene_id == "vox.music" for r in client.rendered)
    assert any(
        "[lux]" in r.getMessage() and "starting both lux legs" in r.getMessage()
        for r in caplog.records
    )


async def test_a_change_that_alters_nothing_costs_nothing_on_the_wire(
    album_of: AlbumFactory,
) -> None:
    # Change signals may leave the visible scene unchanged, in which case nothing should
    # be sent. on_disk=0 matches the cache's pre-refresh default, so the background
    # refresh has nothing to correct.
    service = _FakeService(
        ProgramStatus.idle(), (album_of("aa11bb", name="Mix", on_disk=0),)
    )
    changes = ChangeSignal()
    client = _FakeClient()
    clients = _FakeClients(client)
    sub = MusicPlayerSubsystem(service, changes, clients)

    task = await _run(sub, lambda: bool(client.menus))
    await clients.click_music()
    await _settled(lambda: bool(client.rendered))
    changes.emit()
    await asyncio.sleep(_SETTLE_SECONDS)
    await _stop(task)

    assert len(client.rendered) == 1
    assert client.patched == []


async def test_emit_returns_at_once_even_when_lux_is_slow(
    album_of: AlbumFactory,
) -> None:
    service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))
    changes = ChangeSignal()
    client = _BlockingClient()
    clients = _FakeClients(client)
    sub = MusicPlayerSubsystem(service, changes, clients)

    task = await _run(sub, lambda: clients.hub_calls == 1)
    await clients.click_music()
    await until(lambda: client.scene.shows == 1)  # the install now blocks in lux
    start = time.monotonic()
    changes.emit()  # the single-writer path: project + submit, never the PUT
    elapsed = time.monotonic() - start

    assert elapsed < 2.0  # did not wait on the render, which never ends
    await _stop(task)


async def test_a_failing_click_projection_does_not_kill_the_publisher(
    album_of: AlbumFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A failing first read behind a click is logged and dropped, so both legs keep
    # running and the next click projects onto the still-live drainer.
    service = _FlakyService(ProgramStatus.idle(), (album_of("aa11bb"),))
    client = _FakeClient()
    clients = _FakeClients(client)
    sub = MusicPlayerSubsystem(service, ChangeSignal(), clients)

    with caplog.at_level(logging.ERROR):
        task = await _run(sub, lambda: bool(client.menus))
        await clients.click_music()  # the projection raises -> no push
        await asyncio.sleep(_SETTLE_SECONDS)
        assert client.rendered == []

        await clients.click_music()
        await _settled(lambda: bool(client.rendered))
        assert len(client.rendered) == 1  # the publisher survived and drained it

    await _stop(task)
    assert any("music menu open failed" in r.getMessage() for r in caplog.records)


async def test_repeated_fatal_faults_back_off_until_stop(
    album_of: AlbumFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))
    sub = MusicPlayerSubsystem(service, ChangeSignal(), _FakeClients(_FakeClient()))
    publisher = _CollapsingLeg()
    _inject_legs(sub, publisher, _BlockingLeg())
    delays: list[float] = []

    async def sleep(delay: float) -> None:
        delays.append(delay)
        publisher.runs = 0
        if len(delays) == 5:
            raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await sub.run()
    assert delays == [5, 10, 20, 30, 30]


async def test_a_fatal_leg_fault_restarts_both_legs(
    album_of: AlbumFactory,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(composition, "_RESTART_SECONDS", 0.0)  # no backoff wait
    service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))
    sub = MusicPlayerSubsystem(service, ChangeSignal(), _FakeClients(_FakeClient()))
    publisher = _CollapsingLeg()  # the push leg collapses fatally once
    subscription = _BlockingLeg()  # the sibling the TaskGroup cancels
    _inject_legs(sub, publisher, subscription)

    with caplog.at_level(logging.ERROR):
        task = await _run(sub, lambda: publisher.runs >= 2 and subscription.runs >= 2)
        # The fatal fault did not permanently stop the subsystem: both legs were
        # re-created, so a fresh subscription reconnects and re-registers.
        assert publisher.runs >= 2
        assert subscription.runs >= 2

    await _stop(task)
    assert any("restarting both" in r.getMessage() for r in caplog.records)


async def test_shutdown_cancellation_exits_the_loop_without_restart(
    album_of: AlbumFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(composition, "_RESTART_SECONDS", 0.0)
    service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))
    sub = MusicPlayerSubsystem(service, ChangeSignal(), _FakeClients(_FakeClient()))
    publisher = _BlockingLeg()
    subscription = _BlockingLeg()
    _inject_legs(sub, publisher, subscription)

    task = await _run(sub, lambda: publisher.runs >= 1 and subscription.runs >= 1)
    task.cancel()  # the daemon cancels the fire-and-forget scene task on shutdown
    await asyncio.gather(task, return_exceptions=True)

    # CancelledError is a BaseException: it propagates out of the while loop rather
    # than being caught and retried, so the subsystem tears down instead of looping.
    assert task.cancelled()
    assert publisher.runs == 1
    assert subscription.runs == 1


async def test_cancellation_during_the_restart_backoff_releases_the_worker(
    album_of: AlbumFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A shutdown that lands in the restart sleep still closes the player."""
    monkeypatch.setattr(composition, "_RESTART_SECONDS", 3600.0)
    backing_off = asyncio.Event()

    def note_backoff(*_args: object, **_kwargs: object) -> None:
        backing_off.set()

    monkeypatch.setattr(composition.logger, "exception", note_backoff)
    service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))
    sub = MusicPlayerSubsystem(service, ChangeSignal(), _FakeClients(_FakeClient()))
    _inject_legs(sub, _CollapsingLeg(), _BlockingLeg())
    close = MagicMock()
    monkeypatch.setattr(MusicPlayer, "close", close)

    task = asyncio.create_task(sub.run())
    await backing_off.wait()  # the fault was logged; the loop is about to sleep
    for _ in range(3):
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    close.assert_called_once_with()


async def test_shutdown_cancellation_releases_the_track_count_worker(
    album_of: AlbumFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The daemon cancels the subsystem to stop it; that frees the cache's thread."""
    service = _FakeService(ProgramStatus.idle(), (album_of("aa11bb"),))
    sub = MusicPlayerSubsystem(service, ChangeSignal(), _FakeClients(_FakeClient()))
    publisher, subscription = _BlockingLeg(), _BlockingLeg()
    _inject_legs(sub, publisher, subscription)
    close = MagicMock()
    monkeypatch.setattr(MusicPlayer, "close", close)

    task = await _run(sub, lambda: publisher.runs == 1 and subscription.runs == 1)
    close.assert_not_called()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    close.assert_called_once_with()


def test_the_package_re_exports_nothing() -> None:
    # The daemon (entry ring) reaches the composition root through its own
    # module, so the package's __init__ binds neither facade nor subsystem.
    assert music_player.__all__ == []
    assert "MusicPlayerSubsystem" not in vars(music_player)
    assert "MusicPlayer" not in vars(music_player)
