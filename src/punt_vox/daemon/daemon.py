"""VoxDaemon -- composition root for the voxd audio server."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, ExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from starlette.requests import Request

    from punt_vox.daemon.health import DaemonHealth
    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.router import WebSocketRouter

import typer
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute

from punt_vox.core.paths import run_dir
from punt_vox.daemon.config import BindAddress, DaemonConfig
from punt_vox.daemon.daemon_lifetime import DaemonLifetime
from punt_vox.daemon.output_discard import OutputDiscard
from punt_vox.daemon.port_file import PortFile
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.wiring import ProgramSubsystem
from punt_vox.daemon.server import DaemonServer
from punt_vox.daemon.synthesis import SynthesisPipeline
from punt_vox.daemon.synthesis_backend import SynthesisBackend

DEFAULT_PORT = 8421
DEFAULT_HOST = "127.0.0.1"

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "VoxDaemon",
    "cli",
    "entrypoint",
]


class VoxDaemon:
    """Composition root that wires all daemon subsystems and runs the server."""

    __slots__ = ("_health", "_lifetime", "_router")

    _health: DaemonHealth
    _router: WebSocketRouter
    _lifetime: DaemonLifetime

    def __new__(
        cls, health: DaemonHealth, router: WebSocketRouter, lifetime: DaemonLifetime
    ) -> Self:
        """Serve *router* and *health*; run *lifetime* for as long as it serves."""
        self = super().__new__(cls)
        self._health = health
        self._router = router
        self._lifetime = lifetime
        return self

    def build_app(self) -> Starlette:
        """Build the Starlette ASGI application with lifespan management."""
        return VoxDaemon.starlette(
            health=self._health,
            router=self._router,
            lifespan=self._lifetime.lifespan,
        )

    async def run(self, bind: BindAddress) -> None:
        """Start uvicorn and serve until shutdown."""
        DaemonConfig.install_access_log_filter()
        await DaemonServer(self.build_app(), bind, self).serve()

    def publish(self, port: int) -> None:
        """Advertise the *port* the server bound, in the health and to clients."""
        self._health.set_bound_port(port)
        self._lifetime.publish(port)

    def begin_stop(self) -> None:
        """Prepare for the stop, before the server waits for open requests."""
        self._lifetime.begin_stop()

    @staticmethod
    def _programs_root() -> Path:
        """Return the root directory under which saved Programs live.

        Each Program is a pool directory directly under the music root
        (``~/Music/vox/<name>/``) so desktop music players scan the pools with
        no ``programs/`` segment in the way.
        """
        from punt_vox.core.dirs import default_output_dir

        return default_output_dir()

    @staticmethod
    def build_synthesis(playback: PlaybackQueue) -> SynthesisPipeline:
        """Build the synthesis pipeline that shares *playback*'s mutex.

        The pipeline is handed the adapter that removes a cancelled request's
        output once its worker thread finishes, and the backend that builds its
        provider, key scope, cache entry and usage span; the pipeline itself
        names neither.
        """
        return SynthesisPipeline(
            backend=SynthesisBackend(),
            discards=OutputDiscard,
            playback_mutex=playback.mutex,
        )

    @staticmethod
    def build_lifetime(
        playback: PlaybackQueue,
        programs: ProgramSubsystem,
        run_dir: Path,
        workers: ExitStack,
    ) -> DaemonLifetime:
        """Build what runs while the server is up, advertising in *run_dir*.

        The lifetime gets the production lux clients: only a test composes
        one against a fake luxd.
        """
        return DaemonLifetime(playback, programs, PortFile(run_dir), workers=workers)

    @staticmethod
    def build_programs() -> ProgramSubsystem:
        """Build the Programs subsystem with the production producer and settings.

        The producer and settings are injected into ``ProgramSubsystem`` so tests
        drive it with fakes; :meth:`ProgramSubsystem.production` is the recipe
        the daemon uses.
        """
        return ProgramSubsystem.production(
            VoxDaemon._programs_root(), MpvEngine.production(run_dir() / "mpv.sock")
        )

    @staticmethod
    def _health_handler(
        health: DaemonHealth,
    ) -> Callable[[Request], object]:
        """Return an async handler that serves the minimal health payload."""

        async def _handler(_request: Request) -> JSONResponse:
            return JSONResponse(health.minimal_payload())

        return _handler

    @staticmethod
    def starlette(
        *,
        health: DaemonHealth,
        router: WebSocketRouter,
        lifespan: (
            Callable[[Starlette], AbstractAsyncContextManager[None]] | None
        ) = None,
    ) -> Starlette:
        """Build a Starlette app from pre-wired components."""
        routes: list[Route | WebSocketRoute] = [
            Route("/health", VoxDaemon._health_handler(health), methods=["GET"]),
            WebSocketRoute("/ws", router.handle_connection),
        ]
        return Starlette(routes=routes, lifespan=lifespan)

    @staticmethod
    def entrypoint() -> None:
        """Console script entry point -- invokes the typer CLI."""
        cli()


# Public module API: the voxd console-script entrypoint.
entrypoint = VoxDaemon.entrypoint


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

cli = typer.Typer(add_completion=False)


@cli.callback(invoke_without_command=True)
def main(
    port: int = typer.Option(DEFAULT_PORT, "--port", "-p", help="Listen port"),
    host: str = typer.Option(
        DEFAULT_HOST, "--host", envvar="VOXD_BIND", help="Listen host"
    ),
) -> None:
    """Start the voxd audio server daemon."""
    # Imported here, not at module scope: boot imports this module for the
    # class it composes, so a top-level import back would be a cycle.
    from punt_vox.daemon.boot import boot_daemon

    boot_daemon(BindAddress(host, port))


if __name__ == "__main__":
    cli()
