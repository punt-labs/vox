"""Uvicorn transport setup and bind notification for voxd."""

from __future__ import annotations

import asyncio
import logging
import signal
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Protocol, Self, final, override

import uvicorn

from punt_vox.daemon.crash_logging import CrashLogger

if TYPE_CHECKING:
    from collections.abc import Generator
    from socket import socket

    from starlette.applications import Starlette

    from punt_vox.daemon.config import BindAddress

logger = logging.getLogger(__name__)

# Inbound WebSocket frame cap (uvicorn defaults to 16 MiB). 1 MiB fits the largest
# script: 13 prompts of 4,000 characters, each at most 12 bytes as escaped JSON. It
# denies multi-MB frames that would burden the event loop.
_WS_MAX_FRAME_BYTES = 1024 * 1024
_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)
"""The signals uvicorn shuts down on and re-raises after its shutdown."""


class ServerOwner(Protocol):
    """Who the server tells that it is up, and that it is about to stop."""

    def publish(self, port: int) -> None:
        """Advertise the *port* the server bound."""
        ...

    def begin_stop(self) -> None:
        """Prepare for the stop; the server has yet to finish open requests."""
        ...


@final
class _OwnedServer(uvicorn.Server):
    """A uvicorn server that tells its owner when it is up and when it stops."""

    _owner: ServerOwner

    def report_to(self, owner: ServerOwner) -> None:
        """Tell *owner* of the bound port and of the stop."""
        self._owner = owner

    @override
    async def startup(self, sockets: list[socket] | None = None) -> None:
        await super().startup(sockets)
        if self.should_exit or not self.servers or not self.servers[0].sockets:
            logger.error("Server started but no bound sockets; shutting down")
            # uvicorn's own stop request: serve() shuts down instead of looping.
            self.handle_exit(signal.SIGTERM, None)
            return
        port = self.servers[0].sockets[0].getsockname()[1]
        self._owner.publish(port)
        logger.info("voxd listening on http://%s:%d", self.config.host, port)

    @override
    async def shutdown(self, sockets: list[socket] | None = None) -> None:
        # uvicorn waits here for open requests, and ends the lifespan only after
        # that wait, so the owner hears of the stop from here.
        self._owner.begin_stop()
        await super().shutdown(sockets)


@final
class DaemonServer:
    """Serve voxd and notify its owner after the listening socket binds."""

    __slots__ = ("_server",)

    _server: _OwnedServer

    def __new__(cls, app: Starlette, bind: BindAddress, owner: ServerOwner) -> Self:
        """Configure the ASGI transport, which reports to *owner*."""
        self = super().__new__(cls)
        self._server = _OwnedServer(
            uvicorn.Config(
                app,
                host=bind.host,
                port=bind.port,
                log_config=None,
                log_level="warning",
                access_log=True,
                ws_max_size=_WS_MAX_FRAME_BYTES,
            )
        )
        self._server.report_to(owner)
        return self

    async def serve(self) -> None:
        """Serve until shutdown, publishing the port after startup."""
        # Route fire-and-forget task exceptions to vox.log -- with no stderr
        # handler, the loop's default printer would otherwise write to nowhere.
        CrashLogger(logger).install_loop_handler(asyncio.get_running_loop())
        self._warn_if_exposed()
        with self._stop_signals_end_normally():
            await self._server.serve()

    def _warn_if_exposed(self) -> None:
        host = self._server.config.host
        if host not in ("127.0.0.1", "::1", "localhost"):
            logger.warning(
                "Binding to %s -- voxd is accessible from the network. "
                "Ensure VOXD_TOKEN is set on all clients.",
                host,
            )

    @contextmanager
    def _stop_signals_end_normally(self) -> Generator[None]:
        """Make a stop signal end the process by a normal exit, not by itself.

        uvicorn shuts down on SIGINT or SIGTERM, restores the handlers it
        found, and then re-raises the signal so the process ends the way
        the sender asked. With the default handlers in place that kills
        the process after the shutdown already ran, and Python's own exit
        (atexit hooks, the coverage save under the coverage runner) never
        happens.

        The handler installed here is uvicorn's own stop handler, so a
        signal that lands before uvicorn installs its handler, or after it
        restores this one, is still recorded and still stops the server;
        the re-raise after the shutdown is absorbed the same way, and the
        process exits 0. It is a Python handler, never ``SIG_IGN``: an
        ignored signal is inherited across ``exec``, so a child spawned
        meanwhile could not be stopped by SIGTERM, while a caught one
        resets to the default in the child. Signals can be handled only on
        the main thread; off it uvicorn installs nothing, and neither does
        this.
        """
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        previous = {
            sig: signal.signal(sig, self._server.handle_exit) for sig in _STOP_SIGNALS
        }
        try:
            yield
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
