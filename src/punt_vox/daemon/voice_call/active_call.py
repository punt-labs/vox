"""Identity and lifecycle of the daemon's current voice call."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, cast, final

if TYPE_CHECKING:
    from pathlib import Path
    from uuid import UUID

    from punt_vox.daemon.voice_call.call import VoiceAgentCall
    from punt_vox.daemon.voice_call.call_ending import CallEnding
    from punt_vox.daemon.voice_call.end_reason import EndReason

__all__ = ["ActiveCall"]


@final
class ActiveCall:
    """One call's identity, running task and trace file."""

    __slots__ = ("_call", "_call_id", "_context", "_ending", "_trace_path")
    _call: VoiceAgentCall
    _call_id: UUID
    _context: str
    _ending: CallEnding
    _trace_path: Path

    def __new__(
        cls,
        call_id: UUID,
        call: VoiceAgentCall,
        ending: CallEnding,
        trace_path: Path,
        context: str,
    ) -> Self:
        """Bind resources that belong to the same call."""
        self = super().__new__(cls)
        self._call_id = call_id
        self._call = call
        self._ending = ending
        self._trace_path = trace_path
        self._context = context
        return self

    @property
    def running(self) -> bool:
        """Return whether the call still owns its resources."""
        return self._ending.running

    def is_call(self, call_id: UUID) -> bool:
        """Return whether ``call_id`` names this call."""
        return call_id == self._call_id

    def handoff(self) -> dict[str, object]:
        """Return this call's handoff, or raise why it has none."""
        status = self._call.status()
        if "handoff" not in status:
            raise ValueError(
                "this call was started without a brief, so it has no handoff"
            )
        return cast("dict[str, object]", status["handoff"])

    def status(self) -> dict[str, object]:
        """Return this call's status with its identity and trace."""
        return {
            **self._call.status(),
            "call_id": self._call_id.hex,
            "context": self._context,
            "trace": str(self._trace_path),
        }

    async def wait_connected(self, timeout: float) -> None:
        """Wait for the connection, or for the task to end before connecting.

        A task that ends first has already recorded why; only a task still
        running at the deadline, and still open to a connect-timeout cancel,
        is marked as never having connected. One already being ended for
        another reason (the time limit) keeps that reason and is not failed.
        """
        connected = asyncio.ensure_future(self._call.connected())
        try:
            await asyncio.wait(
                {connected, self._ending.task},
                timeout=timeout,
                return_when="FIRST_COMPLETED",
            )
        finally:
            connected.cancel()
        if not connected.done() and not self._ending.declines("connect-timeout"):
            self._call.mark_failed("the ElevenLabs conversation did not connect")
            await self.cancel(reason="connect-timeout")

    async def cancel(
        self, call_id: UUID | None = None, *, reason: EndReason = "stop"
    ) -> None:
        """End this call for *reason*, rejecting a stop intended for another call."""
        if call_id is not None and call_id != self._call_id:
            raise ValueError("the requested call is no longer current")
        await self._ending.cancel(reason)
