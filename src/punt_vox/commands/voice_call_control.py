"""Typed client for the voice call lifecycle RPCs."""

from __future__ import annotations

from typing import ClassVar, Literal, Self, final

from punt_vox.client_errors import VoxdProtocolError
from punt_vox.commands.voice_call_status import CallStatusView
from punt_vox.daemon_control import DaemonControl
from punt_vox.voxd.voice_call.tool_catalog import ToolCatalog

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
    _rpc: DaemonControl
    _TIMEOUTS: ClassVar = {
        "handoff": 30.0,
        "start_scoped": 60.0,
        "status": 30.0,
        "stop_scoped": 30.0,
    }

    # Teardown deletes the agent and every catalog tool of the current
    # registration and of one replaced one, serially. Each delete is an
    # ownership read then a delete, each up to the provider's 10 s limit:
    # 2 generations x (the agent and each tool) x 2 requests x 10 s, plus a
    # minute for locking and I/O, so a slow batch still returns the ids it
    # refused.
    _TEARDOWN_S: ClassVar[float] = 2 * (1 + len(ToolCatalog.TOOLS)) * 2 * 10.0 + 60.0

    def __new__(cls) -> Self:
        """Bind the call RPC family."""
        self = super().__new__(cls)
        self._rpc = DaemonControl("call")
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
        return await self._send("handoff", self._TIMEOUTS["handoff"], call_id=call_id)

    async def _send(
        self, operation: _CallOperation, timeout: float, **fields: object
    ) -> object:
        """Send *operation*, returning its payload; an old daemon says to upgrade."""
        try:
            return await self._rpc.request(operation, timeout=timeout, **fields)
        except VoxdProtocolError as exc:
            if str(exc) != f"unknown message type: call_{operation}":
                raise
            raise VoxdProtocolError(
                "voxd does not support this call operation; upgrade or restart voxd"
            ) from exc

    async def status_snapshot(self) -> object:
        """Return the daemon's status payload for observation, not call control."""
        return await self._rpc.request("status", timeout=self._TIMEOUTS["status"])

    async def teardown(self) -> None:
        """Remove the managed agent without interpreting the unused call status."""
        await self._rpc.request("teardown", timeout=self._TEARDOWN_S)
