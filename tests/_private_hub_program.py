"""The process behind ``PrivateHub``: Lux's real Hub, and the user who clicks in it.

The Hub serves on a free loopback port, which the first line of output names. Each
line of input is one thing the user does, and is answered with what the Hub then holds.
There is no Display. What one would tell the Hub, the clicks of the user and the Room
each window is in, enters where a Display's messages do.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from importlib import import_module
from typing import TYPE_CHECKING, cast

import anyio
import uvicorn
from punt_lux.wire.model import RemoteEventHandlerInvocation
from punt_lux.wire.model.room_placement import RoomPlacement
from punt_lux.wire.model.session_callback import CallbackInvocation
from starlette.datastructures import Headers

if TYPE_CHECKING:
    from punt_lux.wire.model.ids import SceneId
    from starlette.types import ASGIApp, Receive, Scope, Send

# Lux ships no types for its Hub, so these are loaded by name.
_STORE = import_module("punt_lux.hub.hub_store_factory")
_DISPATCH = import_module("punt_lux.hub.hub_interaction_dispatch")
_LUXD = import_module("punt_lux.hub.luxd")

_LAYOUT = "c" * 32

_LAUNCHED: list[str] = []


def _noting_launches(app: ASGIApp) -> ASGIApp:
    """Return ``app``, with each request that carries a launch put in ``_LAUNCHED``."""

    async def noting(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and "x-lux-launch" in Headers(scope=scope):
            _LAUNCHED.append(f"{scope['method']} {scope['path']}")
        await app(scope, receive, send)

    return noting


def _served() -> int:
    """Start the Hub and return its port."""
    app = _noting_launches(_LUXD.build_app())
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    )
    serving = threading.Thread(target=lambda: anyio.run(server.serve), daemon=True)
    serving.start()
    while not server.started:
        if not serving.is_alive():
            sys.exit("the Hub's server ended before it served")
        time.sleep(0.01)
    return int(server.servers[0].sockets[0].getsockname()[1])


def _entries() -> dict[str, str]:
    """Return the menu entries of every session, each with its id in the menu."""
    return {
        entry.id: CallbackInvocation(connection, entry.id).menu_id
        for connection, session in _STORE.hub_clients.sessions().items()
        for entry in session.callbacks
    }


def _open() -> list[SceneId]:
    """Return the scenes that are on screen."""
    return [
        sid
        for sid in _STORE.hub_display.live_scene_ids()
        if _STORE.hub_display.scene_roots(sid)
    ]


def _place(scene: SceneId) -> None:
    """Tell the Hub which Room the window is in, as a Display does on drawing it."""
    shown = _STORE.hub_display.frames.presentation_for(scene)
    placement = RoomPlacement(
        generation=_STORE.hub_display.frames.generation_of(shown.frame_id),
        serial=time.monotonic_ns(),
        room=shown.initial_room or "",
        layout_id=_LAYOUT,
        minimized=False,
        user_placed=True,
    )
    _DISPATCH.HubInteractionDispatch.dispatch(
        placement.event(shown.frame_id, scene, "")
    )


def _rooms() -> list[str | None]:
    """Return the Room that each open window opened in."""
    frames = _STORE.hub_display.frames
    return [frames.presentation_for(scene).initial_room for scene in _open()]


def _done(request: dict[str, object]) -> RemoteEventHandlerInvocation:
    """Return the message a Display sends for what the user did."""
    if request["do"] == "click":
        return RemoteEventHandlerInvocation(
            element_id=_entries()[str(request["entry"])],
            action="menu",
            value={"room": request["room"]},
        )
    (scene,) = _open()
    frame = _STORE.hub_display.frames.presentation_for(scene).frame_id
    return RemoteEventHandlerInvocation(
        element_id=frame,
        scene_id=scene,
        action="frame_end",
        value=_STORE.hub_display.frames.generation_of(frame).model_dump(),
    )


def _say(line: str) -> None:
    sys.stdout.write(f"{line}\n")
    sys.stdout.flush()


def main() -> None:
    """Serve until the input ends, with the Hub's own account on stderr."""
    logging.basicConfig(level=logging.INFO)
    _say(str(_served()))
    for line in sys.stdin:
        request = cast("dict[str, object]", json.loads(line))
        if request["do"] != "look":
            _DISPATCH.HubInteractionDispatch.dispatch(_done(request))
        for scene in _open():
            _place(scene)
        answer = {"entries": list(_entries()), "rooms": _rooms(), "launched": _LAUNCHED}
        _say(json.dumps(answer))


if __name__ == "__main__":
    main()
