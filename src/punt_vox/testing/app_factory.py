"""The voxd ASGI app wired from test-supplied subsystems."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, asynccontextmanager
from typing import TYPE_CHECKING, final

from punt_vox.daemon.daemon import VoxDaemon
from punt_vox.daemon.handler_registry import HandlerRegistry
from punt_vox.daemon.health import DaemonHealth
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.router import WebSocketRouter
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from starlette.applications import Starlette


__all__ = ["DaemonApp"]


@final
class DaemonApp:
    """Build the daemon's Starlette app, filling in what a test leaves out.

    The production daemon is composed by :class:`DaemonBoot`; this composes the
    same subsystems for a test that wants the real routes and handlers without
    a port, a token file or a boot sequence.
    """

    __slots__ = ()

    @staticmethod
    def build(
        *,
        playback: PlaybackQueue | None = None,  # PY-TS-14: None builds a fresh queue.
        health: DaemonHealth | None = None,  # PY-TS-14: None builds a portless one.
        auth_token: str | None = None,  # PY-TS-14: None leaves the socket open.
    ) -> Starlette:
        """Return the app, wiring a default for every subsystem not given."""
        pb = playback or PlaybackQueue(SystemPlaybackHost())
        hlth = health or DaemonHealth(pb, lambda: 0, 0)
        lifetime = ExitStack()
        handlers = HandlerRegistry(
            synthesis=VoxDaemon.build_synthesis(pb),
            playback=pb,
            programs=VoxDaemon.build_programs(),
            health=hlth,
        ).build(lifetime)
        router = WebSocketRouter(handlers=handlers, auth_token=auth_token)

        @asynccontextmanager
        async def close_workers(_app: Starlette) -> AsyncGenerator[None]:
            try:
                yield
            finally:
                await asyncio.to_thread(lifetime.close)

        return VoxDaemon.starlette(health=hlth, router=router, lifespan=close_workers)
