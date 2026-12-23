"""The one request a command sends voxd, without knowing the transport."""

from __future__ import annotations

from typing import Protocol

__all__ = ["DaemonRpc"]


class DaemonRpc(Protocol):
    """Send one operation of an RPC family; the CLI passes ``DaemonControl``."""

    async def request(
        self, operation: str, *, timeout: float, **fields: object
    ) -> object:
        """Return voxd's result for *operation*, or raise its refusal."""
        ...
