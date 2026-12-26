"""The voxd ASGI app wired from caller-supplied subsystems, with no boot sequence."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, asynccontextmanager
from typing import TYPE_CHECKING, Self, final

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

    The production daemon is composed by :mod:`~punt_vox.daemon.boot`; this composes the
    same subsystems for a test that wants the real routes and handlers without
    a port, a token file or a boot sequence.
    """

    __slots__ = ("_auth_token", "_health", "_playback")
    _playback: PlaybackQueue
    _health: DaemonHealth
    _auth_token: str | None  # PY-TS-14: None leaves the socket open.

    def __new__(
        cls,
        *,
        playback: PlaybackQueue | None = None,  # PY-TS-14: None builds a fresh queue.
        health: DaemonHealth | None = None,  # PY-TS-14: None builds a portless one.
        auth_token: str | None = None,  # PY-TS-14: None leaves the socket open.
    ) -> Self:
        """Hold the given subsystems, with a default for every one not given."""
        self = super().__new__(cls)
        self._playback = playback or PlaybackQueue(SystemPlaybackHost())
        self._health = health or DaemonHealth(self._playback, lambda: 0, 0)
        self._auth_token = auth_token
        return self

    def app(self) -> Starlette:
        """Return a fresh app whose handlers and workers are wired on this call."""
        lifetime = ExitStack()
        handlers = HandlerRegistry(
            synthesis=VoxDaemon.build_synthesis(self._playback),
            playback=self._playback,
            programs=VoxDaemon.build_programs(),
            health=self._health,
        ).build(lifetime)
        router = WebSocketRouter(handlers=handlers, auth_token=self._auth_token)

        @asynccontextmanager
        async def close_workers(_app: Starlette) -> AsyncGenerator[None]:
            try:
                yield
            finally:
                await asyncio.to_thread(lifetime.close)

        return VoxDaemon.starlette(
            health=self._health, router=router, lifespan=close_workers
        )
