"""Send call RPCs to the handlers as a client does, naming the call each concerns."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock
from uuid import uuid4

from starlette.websockets import WebSocket

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.handlers import CallHandlers


async def send(handlers: CallHandlers, msg: dict[str, object]) -> dict[str, object]:
    """Send *msg* exactly as given and return the reply."""
    ws = AsyncMock(spec=WebSocket)
    await handlers.handle({"id": "r", **msg}, ws)
    return cast("dict[str, object]", ws.send_json.call_args.args[0])


async def call_rpc(handlers: CallHandlers, msg: dict[str, object]) -> dict[str, object]:
    """Send *msg*; a start gets a fresh ID and a stop the current call's."""
    if "call_id" in msg or msg["type"] not in ("call_start", "call_stop"):
        return await send(handlers, msg)
    call_id: object = uuid4().hex
    if msg["type"] == "call_stop":
        status = (await send(handlers, {"type": "call_status"}))["result"]
        call_id = cast("dict[str, object]", status).get("call_id", call_id)
    return await send(handlers, {**msg, "call_id": call_id})
