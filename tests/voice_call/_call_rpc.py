"""Send call RPCs to the handlers as a client does, naming the call each concerns."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock
from uuid import uuid4

from starlette.websockets import WebSocket

if TYPE_CHECKING:
    from pathlib import Path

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
        call_id = (await call_status(handlers)).get("call_id", call_id)
    return await send(handlers, {**msg, "call_id": call_id})


async def call_status(handlers: CallHandlers) -> dict[str, object]:
    """Return what the handlers report about the current call."""
    reply = await send(handlers, {"type": "call_status"})
    return cast("dict[str, object]", reply["result"])


async def start_scripted(handlers: CallHandlers, pcm: Path) -> dict[str, object]:
    """Start a call whose only spoken turn is *pcm* and return the reply."""
    script = [{"pcm_path": str(pcm)}]
    return await call_rpc(handlers, {"type": "call_start", "script": script})


async def run_to_end(handlers: CallHandlers, pcm: Path) -> dict[str, object]:
    """Run a scripted call until the far side ends it; return its status.

    The state reads "ended" while the last reply plays out and the departure is
    saved. The stop joins the call's task, after which it has logged its end.
    """
    await start_scripted(handlers, pcm)
    while (status := await call_status(handlers))["state"] == "live":
        await asyncio.sleep(0.01)
    await call_rpc(handlers, {"type": "call_stop"})
    return status
