"""DaemonLifetime -- what voxd runs and advertises while it is up."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import ExitStack, asynccontextmanager
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.background_tasks import BackgroundTasks
from punt_vox.daemon.music_player.composition import MusicPlayerSubsystem

if TYPE_CHECKING:
    from starlette.applications import Starlette

    from punt_vox.daemon.music_player.hub_ports import LuxClientFactory
    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.port_file import PortFile
    from punt_vox.daemon.programs.wiring import ProgramSubsystem

logger = logging.getLogger(__name__)

__all__ = ["DaemonLifetime"]


@final
class DaemonLifetime:
    """The background tasks and the run files that live as long as the server.

    The server's lifespan enters :meth:`lifespan`; the server's bind callback
    calls :meth:`publish`, and it calls :meth:`begin_stop` when it is told to
    stop. The first two touch the same port file, so publishing and
    unpublishing it sit together here rather than split between the server
    and its lifespan.
    """

    __slots__ = (
        "_lux_clients",
        "_playback",
        "_port_file",
        "_programs",
        "_workers",
    )
    _playback: PlaybackQueue
    _programs: ProgramSubsystem
    _port_file: PortFile
    _lux_clients: LuxClientFactory | None
    _workers: ExitStack

    def __new__(
        cls,
        playback: PlaybackQueue,
        programs: ProgramSubsystem,
        port_file: PortFile,
        *,
        # None means voxd's real app-identity clients, resolved against the
        # running luxd. It is a constructor argument rather than a lookup inside
        # ``lifespan`` so that whoever composes the daemon decides which luxd it
        # reaches: a test that drives the real lifespan to exercise task wiring
        # would otherwise connect to the operator's live hub and publish a
        # ``vox.music`` scene from its own scratch store, putting a second
        # "Music" frame on their display beside the real one.
        lux_clients: LuxClientFactory | None = None,
        workers: ExitStack | None = None,  # PY-TS-14: router can omit workers.
    ) -> Self:
        """Hold the subsystems the lifespan runs and the port file it clears."""
        self = super().__new__(cls)
        self._playback = playback
        self._programs = programs
        self._port_file = port_file
        self._lux_clients = lux_clients
        self._workers = workers if workers is not None else ExitStack()
        return self

    def publish(self, port: int) -> None:
        """Advertise the port the server bound, for clients to find."""
        self._port_file.write(port)

    def begin_stop(self) -> None:
        """Prepare for the stop, before the server waits for open requests."""
        self._programs.service.begin_stop()

    @asynccontextmanager
    async def lifespan(self, _app: Starlette) -> AsyncGenerator[None]:
        """Run the playback consumer, the control writer, and the playback loop.

        The Programs subsystem contributes two background tasks: the single
        control-channel writer (the sole mutator of the Program, O2) and the
        playback loop that plays and advances Parts. The music player adds a
        third -- the lux scene publisher, which pushes the initial ``vox.music``
        scene and re-pushes on every change signal. All ride the daemon's
        lifetime and are cancelled on shutdown; a down luxd never blocks them.
        """
        service = self._programs.service
        music = MusicPlayerSubsystem(service, service.changes, self._lux_clients)
        # Two groups because ``creator.shutdown()`` has to land BETWEEN them:
        # the producers stop, then the creations are cancelled, then the consumer
        # stops. Collapsing both into one group would cancel the consumer before
        # ``shutdown()`` and drop whatever draining enqueues.
        producers = BackgroundTasks()
        consumer = BackgroundTasks()
        consumer.start(self._playback.consumer)
        # The mpv supervisor spawns the one program-tier process and keeps it up;
        # the loop waits on it before any load.
        for job in self._programs.lifetime_jobs():
            producers.start(job)
        producers.start(music.run)
        logger.info("Playback, control, loop, mpv supervisor, scene tasks started")
        try:
            yield
        finally:
            # First, before anything slow. uvicorn closed the listening socket
            # and drained connections before this ran, so the run files have
            # already been advertising a voxd without its port; during that
            # time the status reading's holder check is what keeps the token
            # from going out. Unpublishing here, not after the worker and
            # player teardown, stops the files from advertising it any longer.
            # Shutdown is the boundary: whatever the cleanup raises is logged
            # with its traceback, never swallowed, and never stops the exit.
            try:
                self._port_file.remove()
            except Exception:
                logger.exception("Could not clean up serve.port at shutdown")
            await asyncio.to_thread(self._workers.close)
            # Reverse start order: scene, playback, supervisor, then the writer.
            await producers.stop_all()
            service.creator.shutdown()
            await consumer.stop_all()
            logger.info("voxd stopped")
