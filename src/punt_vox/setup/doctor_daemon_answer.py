"""One short-lived request to the running daemon, for a doctor check."""

from __future__ import annotations

import asyncio
from typing import Self, final

from punt_vox.client.daemon_control import DaemonControl
from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
    VoxdRefusedError,
)

__all__ = ["DaemonAnswer"]


@final
class DaemonAnswer:
    """One short-lived daemon request, with connection failures as text."""

    __slots__ = ("_family", "_operation", "_timeout")
    _family: str
    _operation: str
    _timeout: float

    def __new__(cls, family: str, operation: str, *, timeout: float) -> Self:
        """Bind the RPC the check asks for."""
        self = super().__new__(cls)
        self._family = family
        self._operation = operation
        self._timeout = timeout
        return self

    def fetch(self) -> object:
        """Return the daemon's result.

        Raises:
            VoxdConnectionError: If the daemon is unreachable.
            VoxdProtocolError: If the daemon refuses or answers something else.
        """
        return asyncio.run(
            DaemonControl(self._family).request(self._operation, timeout=self._timeout)
        )

    @staticmethod
    def reason(exc: VoxdConnectionError | VoxdProtocolError) -> str:
        """Return the one-line reason a doctor row shows for *exc*.

        A daemon that does not know the message type is serving code older
        than this doctor; the fix is a restart, so the row says so.
        """
        if isinstance(exc, VoxdRefusedError):
            return "daemon not running"
        if str(exc).startswith("unknown message type"):
            return (
                f"{exc}; the running daemon predates this check, run vox daemon restart"
            )
        return str(exc)
