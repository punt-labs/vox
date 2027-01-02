"""The process behind ``PrivateHub``: Lux's real Hub, and the user who clicks in it.

The Hub serves on a free loopback port, which the first line of output names. Each
line of input is what the user does, and is answered with what the Hub then holds.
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
from punt_lux.wire.model.elements.draw import DrawElement
from punt_lux.wire.model.ids import ElementId
from punt_lux.wire.model.room_placement import RoomPlacement
from punt_lux.wire.model.session_callback import CallbackInvocation
from starlette.datastructures import Headers

if TYPE_CHECKING:
    from punt_lux.wire.model.ids import SceneId
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Lux ships no types for its Hub, so these are loaded by name.
_STORE = import_module("punt_lux.hub.hub_store_factory")
_DISPATCH = import_module("punt_lux.hub.hub_interaction_dispatch")
_LUXD = import_module("punt_lux.hub.luxd")

_LAYOUT = "c" * 32

_LAUNCHED: list[str] = []
# The kind of each click and close that is on vox's socket.
_SENT: list[str] = []
# What the Hub was last told about the place of each window.
_PLACED: dict[str, RoomPlacement] = {}


def _noting(app: ASGIApp) -> ASGIApp:
    """Return ``app``, with what ``_LAUNCHED`` and ``_SENT`` hold put in them."""

    async def noting(scope: Scope, receive: Receive, send: Send) -> None:
        async def sending(message: Message) -> None:
            await send(message)
            if message["type"] == "websocket.send":
                # A message on Lux's other websocket, the wake channel, has no kind.
                kind = json.loads(message["text"]).get("kind")
                if kind in ("callback", "request"):
                    _SENT.append(kind)

        if scope["type"] == "http" and "x-lux-launch" in Headers(scope=scope):
            _LAUNCHED.append(f"{scope['method']} {scope['path']}")
        await app(scope, receive, sending)

    return noting


def _served() -> int:
    """Start the Hub and return its port."""
    app = _noting(_LUXD.build_app())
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
    """Tell the Hub which Room a window is in, once, as a Display does on drawing it.

    The Hub takes a second report for a move by the user, and drops what the user did
    in the window before it.
    """
    shown = _STORE.hub_display.frames.presentation_for(scene)
    generation = _STORE.hub_display.frames.generation_of(shown.frame_id)
    room = shown.initial_room or ""
    told = _PLACED.get(shown.frame_id)
    if told is not None and told.matches(generation, room, minimized=False):
        return
    placement = RoomPlacement(
        generation=generation,
        serial=time.monotonic_ns(),
        room=room,
        layout_id=_LAYOUT,
        minimized=False,
    )
    _PLACED[shown.frame_id] = placement
    _DISPATCH.HubInteractionDispatch.dispatch(
        placement.event(shown.frame_id, scene, "")
    )


def _rooms() -> list[str | None]:
    """Return the Room that each open window opened in."""
    frames = _STORE.hub_display.frames
    return [frames.presentation_for(scene).initial_room for scene in _open()]


def _contents() -> list[str]:
    """Return the elements of each open window, as JSON."""
    return [
        json.dumps([root.to_dict() for root in _STORE.hub_display.scene_roots(scene)])
        for scene in _open()
    ]


def _value(scene: SceneId, request: dict[str, object]) -> object:
    """Return what a Display sends as the value of a press on a control."""
    element = _STORE.hub_display.resolve(scene, ElementId(str(request["element"])))
    if isinstance(element, DrawElement):
        return element.selection_value(str(request["value"]))
    return request["value"]


def _clear() -> None:
    """Take every window away, as an agent that clears the display does."""
    for scene in _open():
        frame = _STORE.hub_display.frames.presentation_for(scene).frame_id
        _STORE.hub_display.frames.remove_frame(frame)


def _done(request: dict[str, object]) -> RemoteEventHandlerInvocation:
    """Return the message a Display sends for what the user did."""
    if request["do"] == "click":
        return RemoteEventHandlerInvocation(
            element_id=_entries()[str(request["entry"])],
            action="menu",
            value={"room": request["room"]},
        )
    (scene,) = _open()
    if request["do"] == "press":
        return RemoteEventHandlerInvocation(
            element_id=str(request["element"]),
            scene_id=scene,
            action="press",
            event_kind=str(request["kind"]),
            value=_value(scene, request),
        )
    frame = _STORE.hub_display.frames.presentation_for(scene).frame_id
    return RemoteEventHandlerInvocation(
        element_id=frame,
        scene_id=scene,
        action="frame_end",
        value=_STORE.hub_display.frames.generation_of(frame).model_dump(),
    )


def _together(actions: list[dict[str, object]], within_s: float) -> None:
    """Do every action, and return once all are on vox's socket.

    A frame that stays away ends the program, which a test that was killed can no
    longer do.
    """
    before = len(_SENT)
    for action in actions:
        _do(action)
    deadline = time.monotonic() + within_s
    while (sent := len(_SENT) - before) < len(actions):
        if time.monotonic() > deadline:
            counted = f"{sent} of {len(actions)} frames sent"
            sys.exit(f"{counted} within {within_s:g} seconds: {actions}")
        time.sleep(0.01)


def _do(request: dict[str, object]) -> None:
    """Do one thing the user does, or several together."""
    if request["do"] == "together":
        actions = cast("list[dict[str, object]]", request["actions"])
        _together(actions, cast("float", request["within_s"]))
    elif request["do"] == "clear":
        _clear()
    elif request["do"] != "look":
        _DISPATCH.HubInteractionDispatch.dispatch(_done(request))


def _say(line: str) -> None:
    sys.stdout.write(f"{line}\n")
    sys.stdout.flush()


def main() -> None:
    """Serve until the input ends, with the Hub's own account on stderr."""
    logging.basicConfig(level=logging.INFO)
    _say(str(_served()))
    for line in sys.stdin:
        _do(cast("dict[str, object]", json.loads(line)))
        for scene in _open():
            _place(scene)
        answer = {
            "entries": list(_entries()),
            "rooms": _rooms(),
            "launched": _LAUNCHED,
            "contents": _contents(),
        }
        _say(json.dumps(answer))


if __name__ == "__main__":
    main()
