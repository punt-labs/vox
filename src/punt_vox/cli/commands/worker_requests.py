"""The worker control requests the CLI sends voxd, each within its time budget."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, cast, final

from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.worker_deadlines import WorkerDeadlines

if TYPE_CHECKING:
    from punt_vox.cli.commands.daemon_rpc import DaemonRpc

__all__ = ["WorkerRequests"]


@final
class WorkerRequests:
    """Send short-lived worker requests; voxd owns the lifecycle and the policy."""

    __slots__ = ("_rpc",)
    _rpc: DaemonRpc

    def __new__(cls, rpc: DaemonRpc) -> Self:
        """Send through *rpc*, bound to the ``worker`` family."""
        self = super().__new__(cls)
        self._rpc = rpc
        return self

    async def request(self, operation: str, **fields: str | bool | int) -> object:
        """Return a registry result or surface the daemon's refusal."""
        budgets = {"start": WorkerDeadlines.START, "retire": WorkerDeadlines.RETIRE}
        return await self._rpc.request(
            operation, timeout=budgets.get(operation, WorkerDeadlines.CONTROL), **fields
        )

    @staticmethod
    def paths(reply: object) -> list[str]:
        """Return a ``repos``-family reply as a list of paths.

        Raises:
            VoxdProtocolError: If the daemon answered anything but a list.
        """
        if not isinstance(reply, list):
            raise VoxdProtocolError("expected a list of paths")
        return [str(p) for p in cast("list[object]", reply)]
