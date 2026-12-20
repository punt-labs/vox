"""The reply channel a request handler answers through.

The daemon's websocket reply (:class:`~punt_vox.daemon.wire_reply.WireReply`)
satisfies it; a handler typed against this protocol needs no import of the
websocket layer.
"""

from __future__ import annotations

from typing import Protocol

__all__ = ["ReplyChannel"]


class ReplyChannel(Protocol):
    """One request's reply channel: send frames stamped with its id, or a fault."""

    @property
    def request_id(self) -> str:
        """Return the wire request id stamped onto every frame."""
        ...

    async def send(self, payload: dict[str, object]) -> bool:
        """Send *payload* stamped with the request id; False if the peer had gone."""
        ...

    async def fault(self, fault: BaseException) -> bool:
        """Audit a server-side failure and send a frame with no host path."""
        ...
