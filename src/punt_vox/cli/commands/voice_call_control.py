"""Typed client for the voice call lifecycle RPCs."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Literal, Self, final

from punt_vox.cli.commands.voice_call_status import CallStatusView
from punt_vox.cli.commands.voice_call_teardown import TeardownBudget
from punt_vox.core.client_errors import VoxdProtocolError, VoxdRejectionError

if TYPE_CHECKING:
    from punt_vox.cli.commands.daemon_rpc import DaemonRpc

__all__ = ["CallControl"]

_NO_CALL_ID = "Missing call ID in voxd status; upgrade or restart voxd"

type _StatusOperation = Literal["start_scoped", "status", "stop_scoped"]
type _CallOperation = _StatusOperation | Literal["handoff"]


@final
class CallControl:
    """Frame call requests and validate the status replies.

    Distinct scoped start and stop routes make an older daemon refuse the
    operation instead of silently ignoring the call ID.
    """

    __slots__ = ("_rpc",)
    _rpc: DaemonRpc
    _TIMEOUTS: ClassVar = {"start_scoped": 60.0, "status": 30.0, "stop_scoped": 30.0}

    def __new__(cls, rpc: DaemonRpc) -> Self:
        """Send call operations through *rpc*, bound to the ``call`` family."""
        self = super().__new__(cls)
        self._rpc = rpc
        return self

    async def request(
        self, operation: _StatusOperation, **fields: object
    ) -> CallStatusView:
        """Send a call operation within its time budget and validate the reply."""
        view = CallStatusView(
            await self._send(operation, self._TIMEOUTS[operation], **fields)
        )
        if view.state != "idle" and not view.call_id:
            raise VoxdProtocolError(_NO_CALL_ID)
        return view

    async def handoff(self, call_id: str) -> object:
        """Return voxd's handoff payload for *call_id*, unvalidated."""
        return await self._send("handoff", self._TIMEOUTS["status"], call_id=call_id)

    async def _send(
        self, operation: _CallOperation, timeout: float, **fields: object
    ) -> object:
        """Send *operation*, returning its payload; an old daemon says to upgrade."""
        try:
            return await self._rpc.request(operation, timeout=timeout, **fields)
        except VoxdProtocolError as exc:
            if str(exc) != f"unknown message type: call_{operation}":
                raise
            raise VoxdRejectionError(
                "voxd does not support this call operation; upgrade or restart voxd"
            ) from exc

    async def status_snapshot(self) -> object:
        """Return the daemon's status payload for observation, not call control."""
        return await self._rpc.request("status", timeout=self._TIMEOUTS["status"])

    async def teardown(self) -> None:
        """Remove the managed agent without interpreting the unused call status."""
        await self._rpc.request("teardown", timeout=TeardownBudget().seconds())
