"""Tests for LuxScenePublisher: async render, down/slow luxd never blocks.

Two mandatory properties. The first (design 3.2): a slow or unreachable luxd
must not stall the caller or the event loop, and a lux failure is logged and
dropped, never raised into audio control. The second: a *refresh* must not
reinstall the scene, because an install replaces the whole tree where a patch
leaves focus and tab state alone -- so a track change patches the installed
tree and leaves the window exactly as the user left it, while a menu click
still reinstalls it. The window is the user's: it opens only on ``reinstall`` (the
menu click). After an opening lux never answered, one patch asks lux whether it has the
window, and only then is the scene sent again.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import replace
from typing import TYPE_CHECKING, cast, final

import pytest
from _lux_display_fake import FakeDisplay, NothingPainted
from _lux_frame_fakes import RemovalRefusingClient
from _waiting import until
from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.model.frame_generation import FrameGeneration
from punt_lux.wire.operations import OpError, RenderRequest, SceneShown

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player import lux_scene_publisher
from punt_vox.daemon.music_player.lux_scene_publisher import LuxScenePublisher
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.music_player.tab_bar import TabBar
from punt_vox.daemon.music_player.window_look import WindowLook
from punt_vox.daemon.music_player.wire import MusicTab
from punt_vox.daemon.programs.album_id import AlbumId

from . import design

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import UpdateRequest

    from punt_vox.core.types.programs.status import ProgramStatus
    from punt_vox.daemon.music_player.ports import SceneWithLook
    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]


def _scene(scene_id: str, content: str = "") -> RenderRequest:
    return RenderRequest(
        scene_id=scene_id,
        elements=[
            {"kind": "text", "id": "music.status", "content": content},
            TabBar(((MusicTab.MUSIC, ()),)).to_dict(),
        ],
        title="Music",
    )


def _always(request: RenderRequest) -> SceneWithLook:
    """Return a scene that is ``request`` at every text size."""
    return lambda _: request


def _shown(scene_id: str, content: str = "") -> SceneWithLook:
    return _always(_scene(scene_id, content))


@final
class _FakeSceneAccessor(NothingPainted):
    """Records every show and every update, answering both with success."""

    def __init__(self) -> None:
        self.rendered: list[RenderRequest] = []
        self.patched: list[list[dict[str, object]]] = []

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self.rendered.append(request)
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        assert not isinstance(request, OpError)
        self.patched.append(request.to_wire())
        return SceneShown(scene_id=scene_id)


@final
class _FakeClient:
    """A LuxClient stand-in exposing the ``scene`` accessor."""

    def __init__(self) -> None:
        self.scene = _FakeSceneAccessor()
        self.display = FakeDisplay()


@final
class _DownSceneAccessor(NothingPainted):
    def __init__(self) -> None:
        self.tried = 0

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self.tried += 1
        raise HubUnavailableError("luxd is not running")

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        raise HubUnavailableError("luxd is not running")


@final
class _DownClient:
    """Always unreachable -- what a stopped luxd looks like."""

    def __init__(self) -> None:
        self.scene = _DownSceneAccessor()
        self.display = FakeDisplay()


@final
class _RejectingSceneAccessor(NothingPainted):
    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        return OpError(code="rejected", reason="scene refused")

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        return OpError(code="rejected", reason="scene refused")


@final
class _RejectingClient:
    def __init__(self) -> None:
        self.scene = _RejectingSceneAccessor()
        self.display = FakeDisplay()


@final
class _RestartedSceneAccessor(NothingPainted):
    """Refuses the first update, as a restarted luxd refuses an unknown scene."""

    def __init__(self) -> None:
        self.rendered: list[RenderRequest] = []
        self.updates = 0

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self.rendered.append(request)
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        self.updates += 1
        return OpError(code="not_found", reason="no such scene")


@final
class _RestartedClient:
    def __init__(self) -> None:
        self.scene = _RestartedSceneAccessor()
        self.display = FakeDisplay()


@final
class _BlockingSceneAccessor(NothingPainted):
    """Blocks for a long time inside show -- a slow luxd."""

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self.started.set()
        await asyncio.sleep(5.0)  # slow, but async -- the loop keeps ticking
        return SceneShown(scene_id=request.scene_id)


@final
class _BlockingClient:
    def __init__(self) -> None:
        self.scene = _BlockingSceneAccessor()
        self.display = FakeDisplay()


def _as_client(fake: object) -> LuxClient:
    """Cast a duck-typed publisher stand-in to the LuxClient type the seam wants."""
    return cast("LuxClient", fake)


async def _drain_once(
    publisher: LuxScenePublisher, done: Callable[[], bool] | None = None
) -> None:
    """Run ``publisher`` until ``done``, or for a while when nothing is to happen."""
    task = asyncio.create_task(publisher.run())
    try:
        if done is None:
            await asyncio.sleep(0.1)
        else:
            await until(done)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@final
class _Deliveries:
    """Wait for the publisher to be done with a scene, whether it sends it or not.

    It draws a scene and sends it in one step of the event loop, as the lux of these
    tests answers at once: whoever sees that it was drawn sees what came of it.
    """

    def __init__(self) -> None:
        self._drawn = 0

    def counted(self, request: RenderRequest) -> SceneWithLook:
        """Return the scene ``request``, which counts how often it is drawn."""

        def draw(_: WindowLook) -> RenderRequest:
            self._drawn += 1
            return request

        return draw

    async def one(self, publisher: LuxScenePublisher) -> None:
        """Run ``publisher`` until it has dealt with one more scene."""
        before = self._drawn
        await _drain_once(publisher, lambda: self._drawn > before)


def _logged(caplog: pytest.LogCaptureFixture, part: str) -> bool:
    """Return whether a message in the log contains ``part``."""
    return any(part in r.getMessage() for r in caplog.records)


@pytest.fixture(autouse=True)
def _no_retry_in_between(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the publisher's own retries out of tests that are not about them."""
    monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 30.0)


async def test_run_renders_the_submitted_scene() -> None:
    client = _FakeClient()
    publisher = LuxScenePublisher(lambda: _as_client(client))
    publisher.reinstall(_shown("vox.music"))
    await _drain_once(publisher, lambda: bool(client.scene.rendered))
    assert [r.scene_id for r in client.scene.rendered] == ["vox.music"]


async def test_a_refresh_of_a_window_never_opened_puts_nothing_on_the_wire() -> None:
    client = _FakeClient()
    publisher = LuxScenePublisher(lambda: _as_client(client))
    publisher.submit(_shown("vox.music"))
    await _drain_once(publisher)
    assert (client.scene.rendered, client.scene.patched) == ([], [])


async def test_run_logs_the_push_with_element_count(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = _FakeClient()
    publisher = LuxScenePublisher(lambda: _as_client(client))
    publisher.reinstall(_shown("vox.music"))
    with caplog.at_level(logging.INFO):
        await _drain_once(publisher, lambda: bool(client.scene.rendered))
    pushed = [
        r
        for r in caplog.records
        if "[lux]" in r.getMessage() and "installed vox.music scene" in r.getMessage()
    ]
    assert pushed
    assert "2 elements" in pushed[-1].getMessage()


async def test_submit_neither_connects_nor_renders() -> None:
    connected = False

    def _connect() -> LuxClient:
        nonlocal connected
        connected = True
        return _as_client(_FakeClient())

    LuxScenePublisher(_connect).submit(_shown("vox.music"))  # no run() -> no drain
    assert connected is False  # submit only touches the mailbox


class TestRefreshDoesNotReinstall:
    async def test_a_changed_value_patches_and_never_shows_again(self) -> None:
        # A track change must not re-install the whole tree: the window is
        # already on screen, and only a patch leaves its focus and tab state
        # where the user put them.
        client = _FakeClient()
        publisher = LuxScenePublisher(lambda: _as_client(client))
        task = asyncio.create_task(publisher.run())

        publisher.reinstall(_shown("vox.music", "1 of 12"))
        await until(lambda: bool(client.scene.rendered))
        publisher.submit(_shown("vox.music", "2 of 12"))
        await until(lambda: bool(client.scene.patched))
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

        assert len(client.scene.rendered) == 1  # the install, and only the install
        assert client.scene.patched == [
            [{"id": "music.status", "set": {"content": "2 of 12"}}]
        ]

    async def test_an_identical_render_puts_nothing_on_the_wire(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = _FakeClient()
        publisher = LuxScenePublisher(lambda: _as_client(client))
        deliveries = _Deliveries()
        same = deliveries.counted(_scene("vox.music", "same"))

        with caplog.at_level(logging.DEBUG):
            publisher.reinstall(same)
            await deliveries.one(publisher)
            for _ in range(5):
                publisher.submit(same)
                await deliveries.one(publisher)

        assert len(client.scene.rendered) == 1
        assert client.scene.patched == []
        records = [
            r
            for r in caplog.records
            if r.name == "punt_vox.daemon.music_player.lux_scene_publisher"
        ]
        assert [r.levelno for r in records] == [logging.INFO, *[logging.DEBUG] * 5]
        assert records[0].getMessage() == "[lux] installed vox.music scene (2 elements)"
        assert all(
            "scene unchanged; nothing pushed" in r.getMessage() for r in records[1:]
        )

    async def test_reinstall_shows_even_when_nothing_changed(self) -> None:
        # The Music menu click's answer is the whole scene, identical render or not.
        client = _FakeClient()
        publisher = LuxScenePublisher(lambda: _as_client(client))
        task = asyncio.create_task(publisher.run())

        publisher.reinstall(_shown("vox.music", "same"))
        await until(lambda: bool(client.scene.rendered))
        publisher.reinstall(_shown("vox.music", "same"))
        await until(lambda: len(client.scene.rendered) > 1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

        assert len(client.scene.rendered) == 2


class TestTheClickRegionsReachTheWire:
    """The operator's sequence, observed at the update vox sends to luxd.

    Idle -> album start -> pause: each refresh is a patch on the installed tree,
    and the controls' click regions must ride that patch -- otherwise a click on
    the playing window does nothing, or still means resume.
    """

    @staticmethod
    def _render(album: Album, status: ProgramStatus | None) -> RenderRequest:
        """Render the real music scene for ``album``, idle when ``status`` is None."""
        view = (
            PlayerView.idle()
            if status is None
            else PlayerView.idle().following(status, (album,))
        )
        return AlbumListScene((album,), view).render_request(WindowLook())

    @staticmethod
    def _controls_offered(patches: list[list[dict[str, object]]]) -> list[object]:
        """Return the controls each patch made clickable, by region id."""
        regions = [
            cast("dict[str, list[dict[str, object]]]", op["set"])["regions"]
            for batch in patches
            for op in batch
            if op["id"] == "music.transport"
        ]
        return [design.transport_controls(batch) for batch in regions]

    @staticmethod
    def _offered(scenes: list[RenderRequest]) -> list[object]:
        """Return the controls each whole scene made clickable, by region id."""
        rows = [design.find(s.elements, "music.transport") for s in scenes]
        regions = [cast("list[dict[str, object]]", row["regions"]) for row in rows]
        return [design.transport_controls(scene) for scene in regions]

    async def test_album_start_then_pause_moves_the_click_regions(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        album = album_of("aa11bb", name="Techno Mix", tracks=12)
        playing = playing_of(album, 1, 12)
        client = _FakeClient()
        publisher = LuxScenePublisher(lambda: _as_client(client))
        deliveries = _Deliveries()

        publisher.reinstall(deliveries.counted(self._render(album, None)))
        await deliveries.one(publisher)
        for status in (playing, replace(playing, paused=True)):
            publisher.submit(deliveries.counted(self._render(album, status)))
            await deliveries.one(publisher)

        assert self._offered(client.scene.rendered) == [
            [],
            [
                "prev",
                "back",
                "pause",
                "forward",
                "next",
            ],  # a new tab: the whole scene again
        ]
        assert self._controls_offered(client.scene.patched) == [
            ["prev", "back", "resume", "forward", "next"],
        ]


async def test_a_click_lost_to_a_down_lux_opens_nothing_later() -> None:
    # The click's install never reached lux, which voxd cannot know: the next change
    # asks lux for the window, and as it is not there, only the next click opens it.
    fake = _RestartedClient()
    down = _DownClient()
    sequence: list[LuxClient] = [_as_client(down), _as_client(fake)]
    clients = iter(sequence)
    publisher = LuxScenePublisher(lambda: next(clients))

    task = asyncio.create_task(publisher.run())
    publisher.reinstall(_shown("first"))
    await until(lambda: down.scene.tried > 0)  # drain 1: down -> dropped, client reset
    publisher.submit(_shown("second"))
    await until(lambda: fake.scene.updates > 0)  # drain 2: no window -> closed
    publisher.submit(_shown("third"))
    await asyncio.sleep(0.1)  # drain 3: the window is closed -> nothing
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert (fake.scene.rendered, fake.scene.updates) == ([], 1)


async def test_a_scene_lux_refuses_is_logged_as_an_error_not_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    publisher = LuxScenePublisher(lambda: _as_client(_RejectingClient()))
    publisher.reinstall(_shown("vox.music"))
    with caplog.at_level(logging.DEBUG):
        await _drain_once(publisher, lambda: _logged(caplog, "rejected"))
    rejected = [
        r
        for r in caplog.records
        if "[lux]" in r.getMessage() and "rejected" in r.getMessage()
    ]
    # Lux says not_found for a window that has gone, so any other refusal means that
    # the scene itself is wrong.
    assert [r.levelno for r in rejected] == [logging.ERROR]


async def test_a_rejection_log_names_the_refusals_code_and_reason(
    caplog: pytest.LogCaptureFixture,
) -> None:
    publisher = LuxScenePublisher(lambda: _as_client(_RejectingClient()))
    publisher.reinstall(_shown("vox.music"))
    with caplog.at_level(logging.WARNING):
        await _drain_once(publisher, lambda: _logged(caplog, "rejected"))
    assert any("(rejected: scene refused)" in r.getMessage() for r in caplog.records)


async def _end_with_refused_removal(
    refusal: OpError, caplog: pytest.LogCaptureFixture
) -> list[logging.LogRecord]:
    client = RemovalRefusingClient(refusal)
    publisher = LuxScenePublisher(lambda: _as_client(client))
    with caplog.at_level(logging.INFO):
        await publisher.end("vox.music", FrameGeneration(boot="b", serial=1))
    return [r for r in caplog.records if "ended by the user" in r.getMessage()]


async def test_an_end_whose_removal_is_refused_warns_with_code_and_reason(
    caplog: pytest.LogCaptureFixture,
) -> None:
    refusal = OpError(code="fault", reason="frame store unwritable")
    [record] = await _end_with_refused_removal(refusal, caplog)
    assert (
        record.levelno,
        "fault: frame store unwritable" in record.getMessage(),
    ) == (logging.WARNING, True)


async def test_an_end_whose_content_is_already_gone_logs_at_info(
    caplog: pytest.LogCaptureFixture,
) -> None:
    refusal = OpError(code="not_found", reason="no frame vox.music")
    [record] = await _end_with_refused_removal(refusal, caplog)
    assert (
        record.levelno,
        "not_found: no frame vox.music" in record.getMessage(),
    ) == (logging.INFO, True)


async def test_a_restarted_luxd_closes_the_window_instead_of_reinstalling() -> None:
    # lux restarted while the publisher's REST client never errored, so it still
    # believes its scene is on screen. The first patch meets an unknown scene and
    # is refused; the window is closed, never reinstalled, and later changes put
    # nothing on the wire until the user clicks the menu.
    client = _RestartedClient()
    publisher = LuxScenePublisher(lambda: _as_client(client))
    task = asyncio.create_task(publisher.run())

    publisher.reinstall(_shown("vox.music", "1 of 12"))
    await until(lambda: bool(client.scene.rendered))
    publisher.submit(_shown("vox.music", "2 of 12"))
    await until(lambda: client.scene.updates > 0)
    publisher.submit(_shown("vox.music", "3 of 12"))
    await asyncio.sleep(0.05)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert (client.scene.updates, len(client.scene.rendered)) == (1, 1)


async def test_after_an_unexpected_error_the_next_scene_goes_whole() -> None:
    # Whatever a push raised, what the window shows is unknown: the next scene asks
    # lux for the window with one patch and then writes every field.
    @final
    class _BoomOnceOnUpdateSceneAccessor(NothingPainted):
        def __init__(self) -> None:
            self.shown = 0
            self.patches = 0
            self.boom_next_update = False

        async def show(self, request: RenderRequest) -> SceneShown | OpError:
            self.shown += 1
            return SceneShown(scene_id=request.scene_id)

        async def update(
            self, scene_id: str, request: UpdateRequest | OpError
        ) -> SceneShown | OpError:
            if self.boom_next_update:
                self.boom_next_update = False
                msg = "boom"
                raise RuntimeError(msg)
            self.patches += 1
            return SceneShown(scene_id=scene_id)

    @final
    class _BoomOnceOnUpdateClient:
        def __init__(self) -> None:
            self.scene = _BoomOnceOnUpdateSceneAccessor()
            self.display = FakeDisplay()

    client = _BoomOnceOnUpdateClient()
    publisher = LuxScenePublisher(lambda: _as_client(client))
    task = asyncio.create_task(publisher.run())

    publisher.reinstall(_shown("vox.music", "1 of 12"))
    await until(lambda: client.scene.shown == 1)  # the first push installed cleanly

    client.scene.boom_next_update = True
    publisher.submit(_shown("vox.music", "2 of 12"))  # patch path -> update() raises
    await until(lambda: not client.scene.boom_next_update)

    publisher.submit(_shown("vox.music", "3 of 12"))
    await until(lambda: client.scene.shown > 1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert (client.scene.shown, client.scene.patches) == (2, 1)


async def test_a_slow_render_does_not_block_the_event_loop() -> None:
    client = _BlockingClient()
    publisher = LuxScenePublisher(lambda: _as_client(client))
    publisher.reinstall(_shown("vox.music"))
    task = asyncio.create_task(publisher.run())

    await asyncio.wait_for(client.scene.started.wait(), timeout=1.0)
    # The render is now awaiting a 5s sleep; the event loop must keep ticking --
    # five quick sleeps complete while the slow render is still stuck.
    ticks = 0
    for _ in range(5):
        await asyncio.sleep(0.01)
        ticks += 1
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert ticks == 5


class TestTheTabTheSceneNames:
    """The publisher names the tab the user is on in every scene it sends."""

    async def test_a_menu_click_names_the_known_tab(self) -> None:
        client = _FakeClient()
        publisher = LuxScenePublisher(lambda: _as_client(client))

        publisher.reinstall(_shown("vox.music"))
        await _drain_once(publisher, lambda: bool(client.scene.rendered))

        assert client.scene.rendered[0].elements[1]["active_tab"] == "music"

    async def test_a_report_while_the_window_is_closed_sends_nothing(self) -> None:
        client = _FakeClient()
        publisher = LuxScenePublisher(lambda: _as_client(client))
        publisher.submit(_shown("vox.music"))

        publisher.select_tab(MusicTab.MUSIC)
        await _drain_once(publisher)

        assert (client.scene.rendered, client.scene.patched) == ([], [])


@final
class _Window(NothingPainted):
    """A lux that shows what it is sent, and can be down or have lost the window."""

    def __init__(self) -> None:
        self.scene = self  # the client and its scene accessor are one object here
        self.display = FakeDisplay()
        self.wholes: list[RenderRequest] = []
        self.patches: list[dict[str, object]] = []
        self.down = False
        self.gone = False
        self._publisher = LuxScenePublisher(lambda: _as_client(self))
        self._album = AlbumId("aa11bb")
        self._deliveries = _Deliveries()

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        if self.down:
            raise HubUnavailableError("luxd is not running")
        self.wholes.append(request)
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        assert not isinstance(request, OpError)
        if self.gone:
            return OpError(code="not_found", reason="no such scene")
        self.patches.extend(request.to_wire())
        return SceneShown(scene_id=scene_id)

    def tab(self) -> object:
        """Return the tab the window shows after everything sent to it."""
        shown = next(e for e in self.wholes[-1].elements if e["id"] == "music.tabs")
        named = [
            cast("dict[str, object]", patch["set"])["active_tab"]
            for patch in self.patches
            if patch["id"] == "music.tabs"
        ]
        return named[-1] if named else shown["active_tab"]

    def _scene(self, part: int) -> SceneWithLook:
        source = PlayingSource("night-drive", "Night Drive", self._album)
        view = PlayerView(PlayerMode.PLAYING, source, NowPlaying(index=part, of=12))
        shown = view if part else PlayerView.idle()
        request = AlbumListScene((), shown).render_request(WindowLook())
        return self._deliveries.counted(request)

    async def send(self) -> None:
        """Let the publisher deliver what was submitted last."""
        await self._deliveries.one(self._publisher)

    async def linger(self) -> None:
        """Leave time for what must not be sent."""
        await _drain_once(self._publisher)

    async def open(self, part: int = 0) -> None:
        """Click the menu entry; ``part`` 0 means that nothing plays."""
        self._publisher.reinstall(self._scene(part))
        await self.send()
        self.patches.clear()

    async def play(self, part: int = 1) -> None:
        """Report that ``part`` plays."""
        self._publisher.submit(self._scene(part))
        await self.send()

    async def stop(self) -> None:
        """Report that playback stopped."""
        self.patches.clear()
        await self.play(0)

    async def click(self, tab: MusicTab) -> None:
        """Report the user's click on ``tab``."""
        self._publisher.select_tab(tab)
        await self.send()

    def submit(self, part: int) -> None:
        """Report a change without letting the publisher deliver it yet."""
        self._publisher.submit(self._scene(part))


class TestTheTabsFollowPlayback:
    """What the user sees of the tabs as playback starts, changes and stops."""

    async def test_finding_5_stopping_on_the_playing_tab_shows_music(self) -> None:
        window = _Window()
        await window.open(part=1)
        await window.click(MusicTab.PLAYING)
        assert window.tab() == "playing"

        await window.stop()

        assert window.tab() == "music"

    async def test_finding_8_a_vanished_tab_is_forgotten(self) -> None:
        window = _Window()
        await window.open(part=1)
        await window.click(MusicTab.PLAYING)
        await window.stop()

        await window.play()

        assert window.tab() == "music"

    async def test_finding_9_starting_playback_does_not_move_the_selection(
        self,
    ) -> None:
        window = _Window()
        await window.open()

        await window.play()

        assert len(window.wholes) == 2
        assert window.tab() == "music"

    async def test_one_album_after_another_leaves_the_user_on_the_playing_tab(
        self,
    ) -> None:
        window = _Window()
        await window.open(part=1)
        await window.click(MusicTab.PLAYING)

        window.submit(0)  # the old album ends; the next starts before a delivery
        await window.play(part=2)

        assert window.tab() == "playing"
        assert len(window.wholes) == 1

    async def test_finding_11_a_click_is_answered_and_the_last_one_stays(self) -> None:
        window = _Window()
        await window.open()
        await window.play()  # a whole scene naming Music, which the click crosses

        await window.click(MusicTab.PLAYING)
        assert window.tab() == "playing"
        await window.click(MusicTab.MUSIC)
        assert window.tab() == "music"

    async def test_a_click_on_a_tab_that_has_gone_is_not_remembered(self) -> None:
        window = _Window()
        await window.open()

        await window.click(MusicTab.PLAYING)
        await window.play()

        assert window.tab() == "music"

    async def test_finding_13_a_late_click_on_a_tab_that_came_back_is_accepted(
        self,
    ) -> None:
        window = _Window()
        await window.open(part=1)
        await window.stop()
        await window.play()

        await window.click(MusicTab.PLAYING)

        assert window.tab() == "playing"

    async def test_finding_14_a_part_change_is_a_patch_that_names_no_tab(self) -> None:
        window = _Window()
        await window.open(part=1)
        await window.click(MusicTab.PLAYING)
        window.patches.clear()

        await window.play(part=2)

        assert len(window.wholes) == 1
        assert window.patches
        assert "music.tabs" not in {patch["id"] for patch in window.patches}

    async def test_finding_15_a_menu_click_keeps_the_selected_tab(self) -> None:
        window = _Window()
        await window.open(part=1)
        await window.click(MusicTab.PLAYING)

        await window.open(part=1)

        tabs = next(e for e in window.wholes[-1].elements if e["id"] == "music.tabs")
        assert tabs["active_tab"] == "playing"


class TestWholeScenesNobodyAskedFor:
    """The start and the end of playback resend the window, but never open one."""

    async def test_finding_18_a_window_lux_no_longer_has_is_not_opened(self) -> None:
        window = _Window()
        await window.open()
        window.gone = True

        await window.play()
        window.gone = False
        await window.stop()
        await window.linger()

        assert len(window.wholes) == 1  # the user's click, and nothing since
        assert window.patches == []

    async def test_finding_18_a_closed_window_is_sent_nothing(self) -> None:
        window = _Window()

        await window.play()
        await window.stop()
        await window.linger()

        assert (window.wholes, window.patches) == ([], [])

    async def test_finding_19_a_scene_that_may_have_landed_is_sent_whole_again(
        self,
    ) -> None:
        window = _Window()
        await window.open(part=1)
        window.down = True
        await window.stop()  # lux goes away: whether the tab was removed is unknown
        window.down = False

        await window.play(part=1)  # what lux last confirmed, so no patch would go

        assert len(window.wholes) == 2
        await window.play(part=2)
        assert len(window.wholes) == 2  # known again: back to patches


@final
class _Outage(NothingPainted):
    """A lux that answers, or is away while ``down``; counts every call."""

    def __init__(self) -> None:
        self.scene = self
        self.display = FakeDisplay()
        self.frame = self
        self.down = False
        self.calls = 0
        self.called_at = 0.0
        self.unreachable = 0  # how often no client could be built
        self.shown = ""  # what the window's status line says now
        self.has_window = False
        self.stalls = False  # whether lux obeys, but its answer never comes
        self.refusal: OpError | None = None
        self.connects = True  # whether a client can be built while lux is away
        self.holds = asyncio.Event()  # clear to keep every update waiting
        self.holds.set()
        self.publisher = LuxScenePublisher(self._connect)

    def _connect(self) -> LuxClient:
        if self.down and not self.connects:
            self.unreachable += 1
            raise HubUnavailableError("luxd has no port")
        return _as_client(self)

    def _answer(self) -> None:
        self.calls += 1
        self.called_at = time.monotonic()
        if self.down:
            raise HubUnavailableError("luxd is not running")

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self._answer()
        if self.refusal is not None:
            return self.refusal
        self.shown, self.has_window = str(request.elements[0]["content"]), True
        return self._took(request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        assert not isinstance(request, OpError)
        self._answer()
        await self.holds.wait()
        if not self.has_window:
            return OpError(code="not_found", reason="no such scene")
        if self.refusal is not None:
            return self.refusal
        [patch] = request.to_wire()
        self.shown = str(cast("dict[str, object]", patch["set"])["content"])
        return self._took(scene_id)

    def _took(self, scene_id: str) -> SceneShown:
        if self.stalls:
            raise HubUnavailableError("no reply within 2s")
        return SceneShown(scene_id=scene_id)

    async def remove(self, frame_id: str) -> OpError:
        self.has_window = False
        return OpError(code="not_found", reason=f"no frame {frame_id}")

    @contextlib.asynccontextmanager
    async def running(self) -> AsyncGenerator[None]:
        """Open the window on "playing", with the publisher's task running."""
        task = asyncio.create_task(self.publisher.run())
        self.publisher.reinstall(_shown("vox.music", "playing"))
        try:
            await self.called()
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def called(self, times: int = 1) -> None:
        """Wait until lux has been called ``times`` more, and the caller is done."""
        enough = self.calls + times
        await until(lambda: self.calls >= enough)

    async def lose(self, content: str) -> None:
        """Go away for the one push that carries ``content``."""
        self.down = True
        self.publisher.submit(_shown("vox.music", content))
        await self.called()


class TestAPushLostToAnOutage:
    """A scene lux was away for reaches the window without another change."""

    async def test_it_is_sent_again_by_itself(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.05)
        lux = _Outage()
        async with lux.running():
            await lux.lose("stopped")
            lux.down = False
            await until(lambda: lux.shown == "stopped")

    async def test_the_attempts_grow_further_apart(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.02)
        lux = _Outage()
        async with lux.running():
            await lux.lose("stopped")
            lost = lux.called_at
            await lux.called(4)
            # 0.02, 0.04, 0.08 and 0.16 make 0.3; four times 0.02 would make 0.08.
            assert lux.called_at - lost > 0.28

    async def test_a_reconnect_sends_it_at_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 30.0)
        lux = _Outage()
        async with lux.running():
            await lux.lose("stopped")
            lux.down = False
            lux.publisher.reconnected()
            # Well before the retry, which waits for 30 seconds.
            await until(lambda: lux.shown == "stopped", within_s=15)

    async def test_a_reconnect_with_nothing_lost_sends_nothing(self) -> None:
        lux = _Outage()
        async with lux.running():
            opened = lux.calls
            lux.publisher.reconnected()
            await asyncio.sleep(0.05)
            assert lux.calls == opened

    async def test_a_window_whose_opening_was_lost_stays_closed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.02)
        lux = _Outage()
        lux.down = True
        async with lux.running():
            lux.down = False
            await until(lambda: lux.calls > 1)
            await asyncio.sleep(0.1)
            assert (lux.calls, lux.shown) == (2, "")  # it asked once, for no window

    async def test_a_change_undone_after_a_stall_is_undone_on_screen(self) -> None:
        lux = _Outage()
        async with lux.running():
            lux.stalls = True
            lux.publisher.submit(_shown("vox.music", "stopped"))
            await lux.called()
            assert lux.shown == "stopped"
            lux.stalls = False
            lux.publisher.submit(_shown("vox.music", "playing"))
            await until(lambda: lux.shown == "playing")

    async def test_a_window_lux_opened_without_answering_is_kept_up_to_date(
        self,
    ) -> None:
        lux = _Outage()
        lux.stalls = True
        async with lux.running():
            lux.stalls = False
            lux.publisher.submit(_shown("vox.music", "stopped"))
            await until(lambda: lux.shown == "stopped")

    async def test_a_push_cut_short_is_sent_when_the_publisher_runs_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.02)
        lux = _Outage()
        async with lux.running():
            pass
        lux.holds.clear()
        lux.publisher.submit(_shown("vox.music", "stopped"))
        await _drain_once(lux.publisher, lambda: lux.calls > 1)
        lux.holds.set()
        await _drain_once(lux.publisher, lambda: lux.shown == "stopped")

    async def test_a_window_the_user_closed_meanwhile_stays_closed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.05)
        lux = _Outage()
        async with lux.running():
            await lux.lose("stopped")
            await lux.publisher.end("vox.music", FrameGeneration(boot="b", serial=1))
            lux.down = False
            sent = lux.calls
            await asyncio.sleep(0.2)
            assert (lux.calls, lux.shown) == (sent, "playing")

    async def test_a_lux_that_cannot_be_reached_twice_leaves_the_window_open(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.02)
        lux = _Outage()
        lux.connects = False
        async with lux.running():
            await lux.lose("stopped")
            await until(lambda: lux.unreachable > 0)
            lux.down = False
            await until(lambda: lux.shown == "stopped")

    async def test_a_scene_that_cannot_be_drawn_once_is_drawn_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.02)
        lux = _Outage()
        faults = [RuntimeError("no drawing")]

        def draw(look: WindowLook) -> RenderRequest:
            if faults:
                raise faults.pop()
            return _shown("vox.music", "stopped")(look)

        async with lux.running():
            lux.publisher.submit(draw)
            await until(lambda: lux.shown == "stopped")


class TestAMenuClickAndAClose:
    """The later of the two decides, also while a push is on its way to lux."""

    @staticmethod
    async def _close(lux: _Outage) -> asyncio.Task[None]:
        """Close the window, whose removal waits for the push in flight."""
        generation = FrameGeneration(boot="b", serial=1)
        end = asyncio.create_task(lux.publisher.end("vox.music", generation))
        await asyncio.sleep(0.01)
        assert not end.done()
        return end

    async def test_a_click_after_the_close_opens_the_window(self) -> None:
        lux = _Outage()
        async with lux.running():
            lux.holds.clear()
            lux.publisher.submit(_shown("vox.music", "stopped"))
            await lux.called()
            end = await self._close(lux)
            lux.publisher.reinstall(_shown("vox.music", "again"))
            lux.holds.set()
            await end
            await until(lambda: lux.shown == "again")
            assert lux.has_window

    async def test_a_click_before_the_close_opens_nothing(self) -> None:
        lux = _Outage()
        async with lux.running():
            lux.holds.clear()
            lux.publisher.submit(_shown("vox.music", "stopped"))
            await lux.called()
            lux.publisher.reinstall(_shown("vox.music", "again"))
            end = await self._close(lux)
            lux.holds.set()
            await end
            await asyncio.sleep(0.1)
            assert (lux.shown, lux.has_window) == ("stopped", False)


class TestTheLogSaysWhyTheWindowIsStale:
    """Each new reason is said once, however long it lasts."""

    @pytest.mark.parametrize(
        ("lost", "said"),
        [
            ("refused", "the window did not open"),
            ("no port", "window closed until the user opens it"),
        ],
    )
    async def test_a_click_nothing_follows_is_said_to_leave_the_window_closed(
        self, caplog: pytest.LogCaptureFixture, lost: str, said: str
    ) -> None:
        lux = _Outage()
        if lost == "refused":
            lux.refusal = _BAD
        else:
            lux.down, lux.connects = True, False
        lux.publisher.reinstall(_shown("vox.music", "playing"))
        await _drain_once(lux.publisher, lambda: _logged(caplog, "[lux]"))
        assert _logged(caplog, said)
        assert not _logged(caplog, "later")

    @pytest.mark.parametrize("failure", ["refused", "lost", "not drawn"])
    async def test_a_click_that_fails_like_the_scene_before_it_is_said_again(
        self, caplog: pytest.LogCaptureFixture, failure: str
    ) -> None:
        def scene(look: WindowLook) -> RenderRequest:
            if failure == "not drawn":
                raise ValueError("private")
            return _shown("vox.music", "again")(look)

        def failures() -> list[int]:
            words = ("rendering error", "click was refused", "scene push lost")
            said = [r for r in caplog.records if any(w in r.message for w in words)]
            return [r.levelno for r in said]

        caplog.set_level(logging.DEBUG)
        lux = _Outage()
        async with lux.running():
            generation = FrameGeneration(boot="b", serial=1)
            await lux.publisher.end("vox.music", generation)
            lux.down = failure == "lost"
            lux.refusal = _BAD if failure == "refused" else None
            lux.publisher.reinstall(scene)
            await until(lambda: len(failures()) == 1)
            lux.publisher.reinstall(scene)
            await until(lambda: len(failures()) == 2)
        assert logging.DEBUG not in failures()

    async def test_a_fault_that_stays_is_an_error_once(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.01)
        lux = _Outage()

        def said() -> list[int]:
            found = [r for r in caplog.records if "rendering error" in r.getMessage()]
            return [r.levelno for r in found]

        def broken(_: WindowLook) -> RenderRequest:
            raise ValueError("private")

        async with lux.running():
            lux.publisher.submit(broken)
            await until(lambda: len(said()) > 2)
        assert said()[0] == logging.ERROR
        assert set(said()[1:]) == {logging.DEBUG}

    async def test_every_change_of_the_reason_is_logged_once(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(lux_scene_publisher, "_RETRY_SECONDS", 0.01)
        lux = _Outage()
        async with lux.running():
            caplog.clear()
            await lux.lose("stopped")
            for down, refusal in (
                (False, _BAD),
                (False, OpError(code="fault", reason="no answer")),
                (True, None),
            ):
                lux.down, lux.refusal = down, refusal
                for _ in range(3):  # only the first has something new to say
                    lux.publisher.reconnected()
                    await lux.called()

        said = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
        reasons = ("unavailable", "rejected: bad", "fault: no answer", "unavailable")
        assert len(said) == len(reasons)
        assert all(part in line for part, line in zip(reasons, said, strict=True))


@final
class _Judge(NothingPainted):
    """A lux with the window open that refuses what the test tells it to."""

    def __init__(self) -> None:
        self.scene = self
        self.display = FakeDisplay()
        self.shows: OpError | None = None
        self.updates: OpError | None = None
        self.wholes = 0
        self.publisher = LuxScenePublisher(lambda: _as_client(self))
        self._deliveries = _Deliveries()

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        if self.shows is not None:
            return self.shows
        self.wholes += 1
        return SceneShown(scene_id=request.scene_id)

    async def update(
        self, scene_id: str, request: UpdateRequest | OpError
    ) -> SceneShown | OpError:
        return self.updates or SceneShown(scene_id=scene_id)

    async def push(self, content: str, title: str = "Music") -> None:
        """Submit a scene; another ``title`` cannot be patched, so it goes whole."""
        request = _scene("vox.music", content).model_copy(update={"title": title})
        self.publisher.submit(self._deliveries.counted(request))
        await self._deliveries.one(self.publisher)

    async def open(self) -> None:
        """Open the window as the user does."""
        self.publisher.reinstall(self._deliveries.counted(_scene("vox.music", "one")))
        await self._deliveries.one(self.publisher)


_BAD = OpError(code="rejected", reason="bad field")
_GONE = OpError(code="not_found", reason="scene 'vox.music' is not shown")


class TestASceneLuxRefuses:
    """Lux tells a window that has gone apart from a scene that is wrong."""

    async def test_a_refused_whole_scene_leaves_the_window_open(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        lux = _Judge()
        await lux.open()
        lux.shows = _BAD

        await lux.push("two", title="Other")
        [record] = [r for r in caplog.records if "rejected: bad field" in r.message]
        assert record.levelno == logging.ERROR
        assert "closed" not in record.message

        lux.shows = None
        await lux.push("three")
        assert lux.wholes == 2

    async def test_a_refused_refresh_behind_a_refused_click_is_an_error(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Lux refuses the scene itself here, so the quiet line of the click must not
        # hide the refresh that fails behind it.
        caplog.set_level(logging.DEBUG)
        lux = _Judge()
        await lux.open()
        lux.shows = _BAD
        await lux.open()
        await lux.push("two", title="Other")
        said = [r for r in caplog.records if "rejected: bad field" in r.message]
        assert [r.levelno for r in said] == [logging.INFO, logging.ERROR]
        assert ["menu click" in r.message for r in said] == [True, False]

    async def test_a_refused_patch_is_followed_by_a_whole_scene(self) -> None:
        # Lux refuses every patch of a scene it could not draw, the check included,
        # until a whole one replaces it.
        lux = _Judge()
        await lux.open()
        lux.updates = _BAD

        await lux.push("two")
        await lux.push("three")

        assert lux.wholes == 2

    async def test_a_refusal_as_not_found_closes_the_window(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        lux = _Judge()
        await lux.open()
        lux.updates = _GONE

        await lux.push("two")
        lux.updates = None
        await lux.push("three", title="Other")

        assert lux.wholes == 1
        [record] = [r for r in caplog.records if "window closed" in r.message]
        assert record.levelno == logging.WARNING

    async def test_a_refused_opening_leaves_the_window_closed(self) -> None:
        lux = _Judge()
        lux.shows = _BAD
        await lux.open()

        lux.shows = None
        await lux.push("two")

        assert lux.wholes == 0
