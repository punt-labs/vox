"""Type definitions for the voxd package."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

__all__ = ["MessageHandler"]


class MessageHandler(Protocol):
    """Protocol for WebSocket message handlers."""

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Handle a decoded message and send replies on its WebSocket."""
        ...
