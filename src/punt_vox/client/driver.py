"""Drive one :class:`~punt_vox.client.vox_client.VoxClient` call from sync code.

Hooks and CLI commands are short-lived, so each call opens a fresh connection,
awaits one operation, and closes: pooling would add complexity for no gain. An
operation is a Callable factory (``lambda c: c.synthesize(...)``), which keeps
each ``VoxClient`` method's precise return type through the bridge; a
``getattr``-based dispatch would force a ``# type: ignore`` on every caller.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
from collections.abc import Callable, Coroutine
from typing import Any, Self, final

from punt_vox.client.call import BoundedCall
from punt_vox.client.env import DaemonEnv
from punt_vox.client.vox_client import VoxClient

__all__ = ["SyncDriver"]


@final
class SyncDriver:
    """Open a connection to ``voxd``, run one operation on it, and close it.

    When the caller is already inside a running event loop (the MCP server),
    ``asyncio.run`` would raise, so the operation runs on a fresh loop in a
    worker thread instead. With no arguments, host, port, and token resolve
    from the ``VOXD_*`` environment variables and the daemon's run-directory
    files.
    """

    __slots__ = ("_host", "_port", "_token")

    _host: str
    _port: int | None  # None: the client reads the port the daemon published.
    _token: str | None  # None: the client reads the daemon's token file.

    def __new__(
        cls,
        host: str | None = None,  # None: the VOXD_HOST environment default.
        port: int | None = None,
        token: str | None = None,
    ) -> Self:
        """Bind the daemon address and token every connection uses."""
        self = super().__new__(cls)
        self._host = host if host is not None else DaemonEnv.read().host()
        self._port = port
        self._token = token
        return self

    def drive[T](
        self,
        op: Callable[[VoxClient], Coroutine[Any, Any, T]],
        *,
        # None: no overall bound; the client's own per-step timeouts apply.
        within_s: float | None = None,
    ) -> T:
        """Open a connection, run *op* on it, close it, and return its result.

        An optional *within_s* bounds the entire call, connection setup included.
        """
        client = VoxClient(host=self._host, port=self._port, token=self._token)
        coro = BoundedCall(within_s).run(client, op)
        if self._loop_is_running():
            return self._run_in_thread(coro)
        return asyncio.run(coro)

    @staticmethod
    def _loop_is_running() -> bool:
        """Return True when called from within a running event loop."""
        try:
            return asyncio.get_running_loop().is_running()
        except RuntimeError:
            return False

    @staticmethod
    def _run_in_thread[T](coro: Coroutine[Any, Any, T]) -> T:
        """Drive *coro* to completion on a fresh loop in a worker thread."""
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result()
