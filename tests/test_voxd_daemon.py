"""Integration test for ``DaemonLifetime.lifespan`` -- the background-task wiring.

The lifespan starts three background tasks (playback consumer, the sole control
writer, and the playback loop). This drives the real lifespan context and asserts
(a) all three tasks are announced started and (b) a command posted to the service
is *applied end-to-end* by the running control writer -- the daemon-level guard
that a posted transition is actually listened to, never dropped on the floor.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import ExitStack
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Self, final

import httpx
import uvicorn
from _waiting import until
from plain_albums.conftest import write_mp3
from programs.conftest import seed_album

from punt_vox.client.vox_client import VoxClient
from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.mode import Mode
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.background_tasks import BackgroundTasks
from punt_vox.daemon.config import BindAddress
from punt_vox.daemon.daemon import VoxDaemon, entrypoint
from punt_vox.daemon.daemon_lifetime import DaemonLifetime
from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.health import DaemonHealth
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.port_file import PortFile
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.wiring import ProgramSubsystem
from punt_vox.daemon.router import WebSocketRouter
from punt_vox.daemon.system_handlers import HealthHandler
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

if TYPE_CHECKING:
    from pathlib import Path

    import pytest
    from punt_lux.client import LuxClient
    from punt_lux.client.end_server import EndServer
    from punt_lux.client.hub_client import CallbackHandler, ConnectHandler, EventHandler
    from starlette.applications import Starlette

    from punt_vox.daemon.music_player.hub_ports import HubListener
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.producer import PartSpec
    from punt_vox.daemon.programs.service import ProgramService


_ONE = PromptSet(base="one", variations=())


@final
class _BlockingProducer:
    """A producer whose generation never completes -- a creation stays running.

    Keeps every track of a creation in flight, so a test sees a creation that
    is running and never finishes while the daemon's lifespan is up.
    """

    __slots__ = ()

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        """Block forever; a fill awaiting this never delivers a Part."""
        await asyncio.Event().wait()
        raise AssertionError  # unreachable -- the await never returns


@final
class _CountingLux:
    """A LuxClientFactory double that records leg requests and never connects.

    The lifespan composes the music player, whose subscription leg asks for a
    hub within a few hundred milliseconds of the scene task starting. With no
    factory injected the subsystem builds ``VoxLuxClients()`` -- the production
    identity resolved against whatever luxd is running -- so the suite reached
    the operator's live hub and published a ``vox.music`` scene from its own
    scratch store, standing a second "Music" frame beside the real one on their
    display.

    Both methods raise after counting, which is what a down luxd looks like to
    the subsystem: its legs are guarded and retry, so a raise exercises that
    path rather than wedging the lifespan. The counts are the assertion --
    raising alone proves nothing, because both legs run inside tasks whose
    exceptions are discarded when the lifespan cancels them.
    """

    __slots__ = ("client_calls", "hub_calls")
    client_calls: int
    hub_calls: int

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.client_calls = 0
        self.hub_calls = 0
        return self

    def serving(self, ends: EndServer) -> Self:
        _ = ends
        return self

    def client(self) -> LuxClient:
        self.client_calls += 1
        msg = "test double: no lux client leg is built"
        raise RuntimeError(msg)

    def hub(
        self,
        on_event: EventHandler,
        on_callback: CallbackHandler,
        on_connect: ConnectHandler,
    ) -> HubListener:
        self.hub_calls += 1
        msg = "test double: no lux hub leg is built"
        raise RuntimeError(msg)


@final
@dataclass(frozen=True, slots=True)
class _Rig:
    """A test daemon and the parts a test drives or inspects directly."""

    daemon: VoxDaemon
    lifetime: DaemonLifetime
    programs: ProgramSubsystem
    workers: ExitStack

    def app(self) -> Starlette:
        """Return the daemon's ASGI app, as the server would build it."""
        return self.daemon.build_app()


def _daemon(tmp_path: Path, lux: _CountingLux | None = None) -> _Rig:
    """Build a VoxDaemon with a blocking producer and one two-track album."""
    lux = lux if lux is not None else _CountingLux()
    seed_album(tmp_path / "programs", 1, 2)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    playback = PlaybackQueue(SystemPlaybackHost())
    programs = ProgramSubsystem(
        tmp_path / "programs",
        _BlockingProducer(),
        MpvEngine.production(tmp_path / "mpv.sock"),
        DaemonSettings,
    )
    health = DaemonHealth(playback, lambda: 0, 0)
    handlers = programs.handlers()
    handlers["health"] = HealthHandler(health=health)
    router = WebSocketRouter(handlers=handlers, auth_token=None)
    workers = ExitStack()
    lifetime = DaemonLifetime(
        playback, programs, PortFile(run_dir), lux_clients=lux, workers=workers
    )
    daemon = VoxDaemon(health=health, router=router, lifetime=lifetime)
    return _Rig(daemon, lifetime, programs, workers)


async def _wait_for_hub_leg(lux: _CountingLux) -> None:
    """Yield until the subscription asks ``lux`` for a hub leg, or give up.

    Polling rather than sleeping a fixed span: the leg is requested as soon as
    the scene task runs, so a wall-clock wait is both slower than needed and
    flaky under load. Returning without the leg is not an error here -- the
    caller's assertion is what reports it, with the diagnosis.
    """
    for _ in range(2000):
        if lux.hub_calls:
            return
        await asyncio.sleep(0)


async def _wait_for_mode(service: ProgramService, mode: Mode) -> bool:
    """Poll the service's status until it reaches ``mode`` (or give up)."""
    for _ in range(500):
        if service.status().mode is mode:
            return True
        await asyncio.sleep(0)
    return False


async def test_port_zero_reports_the_bound_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    port_file = tmp_path / "run" / "serve.port"
    reports: list[object] = []

    async def query_health(_server: uvicorn.Server) -> None:
        port = int(port_file.read_text())
        async with httpx.AsyncClient(trust_env=False) as http:
            response = await http.get(f"http://127.0.0.1:{port}/health")
            response.raise_for_status()
        async with VoxClient(host="127.0.0.1", port=port) as client:
            health = await client.health()
        reports.extend([port, response.json()["port"], health.port])

    monkeypatch.setattr(uvicorn.Server, "main_loop", query_health)
    await _daemon(tmp_path).daemon.run(BindAddress("127.0.0.1", 0))

    bound_port, http_port, websocket_port = reports
    assert (http_port, websocket_port) == (bound_port, bound_port)


async def test_lifespan_starts_tasks_and_applies_a_command(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig = _daemon(tmp_path)
    app = rig.app()
    service = rig.programs.service

    with caplog.at_level(logging.INFO, logger="punt_vox.daemon.daemon_lifetime"):
        async with rig.lifetime.lifespan(app):
            # (a) the background tasks (incl. the mpv supervisor and the scene
            # publisher) were announced. mpv is absent in the test sandbox, so its
            # spawn fails -- but the daemon stays up and applies commands anyway,
            # proving the program tier's absence never takes the daemon down.
            assert any(
                "mpv supervisor, scene tasks started" in r.getMessage()
                for r in caplog.records
            )
            # (b) a posted command is applied end-to-end by the running writer.
            assert service.status().mode is Mode.OFF
            service.replay_album(AlbumId("a3f1c9"))
            applied = await _wait_for_mode(service, Mode.PLAYING)

    assert applied  # the control writer listened and applied the switch


async def test_lifespan_indexes_a_folder_copied_into_the_music_root(
    tmp_path: Path,
) -> None:
    rig = _daemon(tmp_path)
    folder = tmp_path / "programs" / "Copied"
    write_mp3(folder / "a song.mp3")
    async with rig.lifetime.lifespan(rig.app()):
        await until((folder / "manifest.json").exists)


async def test_lifespan_creation_starts_no_playback(tmp_path: Path) -> None:
    """``music create`` in a running daemon starts a creation and plays nothing."""
    rig = _daemon(tmp_path)
    app = rig.app()
    service = rig.programs.service

    async with rig.lifetime.lifespan(app):
        made = service.creator.create(
            StartRequest(style="techno", vibe="calm", name="mix", prompts=_ONE)
        )
        started_playing = await _wait_for_mode(service, Mode.PLAYING)
        creating = service.creator.making()

    assert (made.indices, started_playing, len(creating)) == ((1,), False, 1)


async def test_daemon_shutdown_logs_failed_jobs_and_still_releases_resources(
    caplog: pytest.LogCaptureFixture,
) -> None:
    tasks = BackgroundTasks()
    released = asyncio.Event()

    async def hold_resource() -> None:
        try:
            await asyncio.Future[None]()
        finally:
            released.set()

    async def finish() -> None:
        return None

    async def fail() -> None:
        msg = "background job failed"
        raise RuntimeError(msg)

    tasks.start(hold_resource)
    tasks.start(finish)
    tasks.start(fail)
    await asyncio.sleep(0)
    await tasks.stop_all()

    assert released.is_set()
    assert "failed before shutdown cancelled it" in caplog.text
    assert "RuntimeError: background job failed" in caplog.text


async def test_lifespan_asks_the_injected_factory_for_its_lux_legs(
    tmp_path: Path,
) -> None:
    """The lifespan's lux legs come from the injected factory, never production.

    The regression this guards is the whole reason the factory is a constructor
    argument. The lifespan composes the music player, whose subscription asks
    for a hub leg a few hundred milliseconds into the scene task. Before the
    injection that leg was ``VoxLuxClients()`` -- voxd's production identity
    against whatever luxd is running -- so this suite connected to the
    operator's live hub and published a ``vox.music`` scene built from its own
    scratch store. The row they saw was this module's own
    ``turn_on(style="techno", ..., name="mix")``: the Album cell is the name, the
    Genre cell is the style, and the blocking producer leaves Tracks at 0.

    The assertion is the call *count*, not an exception. Both legs run inside
    tasks the lifespan cancels on exit, and a task's exception is discarded
    unless awaited -- so a factory that merely raised would pass this test even
    if production clients were being built.
    """
    lux = _CountingLux()
    rig = _daemon(tmp_path, lux)
    app = rig.app()

    async with rig.lifetime.lifespan(app):
        await _wait_for_hub_leg(lux)

    assert lux.hub_calls >= 1, (
        "the lifespan never asked the injected factory for a hub leg -- either "
        "the subsystem stopped building one (make this test follow it) or it is "
        "building one from somewhere else, which means production clients"
    )


async def test_lifespan_cancels_tasks_on_exit(tmp_path: Path) -> None:
    """After the lifespan exits, the daemon's background tasks are stopped."""
    rig = _daemon(tmp_path)
    app = rig.app()
    before = len(asyncio.all_tasks())

    async with rig.lifetime.lifespan(app):
        await asyncio.sleep(0)
        assert len(asyncio.all_tasks()) > before  # tasks are live inside

    await asyncio.sleep(0)
    # The three tasks were cancelled on exit -- back to the baseline count.
    assert len(asyncio.all_tasks()) <= before + 1


async def test_lifespan_unpublishes_before_the_slow_teardown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """serve.port and serve.pid go first: the socket is already closed, so a
    lingering publisher must not stay advertised through the worker and
    player teardown."""
    order: list[str] = []

    def record_unpublish(self: PortFile) -> None:
        order.append("unpublish")

    monkeypatch.setattr(PortFile, "remove", record_unpublish)
    rig = _daemon(tmp_path)
    rig.workers.callback(order.append, "workers")
    app = rig.app()
    async with rig.lifetime.lifespan(app):
        await asyncio.sleep(0)
    assert order == ["unpublish", "workers"]


async def test_lifespan_logs_a_port_file_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A failure removing serve.port at shutdown is logged with its traceback."""

    def broken(self: PortFile) -> None:
        msg = "run directory vanished"
        raise RuntimeError(msg)

    monkeypatch.setattr(PortFile, "remove", broken)
    rig = _daemon(tmp_path)
    app = rig.app()

    with caplog.at_level(logging.ERROR, logger="punt_vox.daemon.daemon_lifetime"):
        async with rig.lifetime.lifespan(app):
            await asyncio.sleep(0)

    failures = [
        r
        for r in caplog.records
        if r.name == "punt_vox.daemon.daemon_lifetime" and r.levelno == logging.ERROR
    ]
    assert len(failures) == 1
    assert "serve.port" in failures[0].getMessage()
    assert failures[0].exc_info
    assert "run directory vanished" in str(failures[0].exc_info[1])


def test_build_lifetime_advertises_in_the_given_run_dir(tmp_path: Path) -> None:
    """The boot's lifetime publishes the bound port in the config's run dir."""
    rig = _daemon(tmp_path)
    run_dir = tmp_path / "boot-run"
    run_dir.mkdir()
    lifetime = VoxDaemon.build_lifetime(
        PlaybackQueue(SystemPlaybackHost()), rig.programs, run_dir, ExitStack()
    )

    lifetime.publish(43211)

    assert (run_dir / "serve.port").read_text().strip() == "43211"


def test_voxd_console_script_runs_the_daemon_entrypoint() -> None:
    """The installed ``voxd`` command loads the daemon module's entrypoint."""
    (script,) = entry_points(group="console_scripts", name="voxd")

    assert script.value == "punt_vox.daemon.daemon:entrypoint"
    assert script.load() is entrypoint
