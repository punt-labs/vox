"""The ``program_settings`` wire handler: shuffle, repeat and speed of one kind."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.playback_settings import SettingsRequest
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.service import ProgramService

__all__ = ["SettingsHandler"]

_WIRE_TYPE = "program_settings"


@final
class SettingsHandler:
    """Change the settings a message names, and reply with all of its kind's."""

    __slots__ = ("_service",)
    _service: ProgramService

    def __new__(cls, service: ProgramService) -> Self:
        """Create a handler over *service*."""
        self = super().__new__(cls)
        self._service = service
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Reply with the settings after the change, or say why it was refused."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            request = SettingsRequest.from_wire(JsonObject(msg, _WIRE_TYPE))
            transport = self._service.transport
            change = transport.choices.change(request)
        except ValueError as exc:
            await reply.reject_or_fault(exc)
            return
        fields = {"kind": request.kind.value, **change.to_dict()}
        await reply.send({"type": _WIRE_TYPE, **fields})
