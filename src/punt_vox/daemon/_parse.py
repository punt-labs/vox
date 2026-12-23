"""Low-level wire-frame helpers for voxd handlers.

Inbound: extract optional typed values from a message dict. Outbound: send a
reply frame in a way that survives a client that has already disconnected --
grouped here as the one place low-level WebSocket-frame marshalling lives, so
every handler shares one parse path and one disconnect-safe send path.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from starlette.websockets import WebSocketDisconnect

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

__all__ = ["WireMessage", "safe_send"]

logger = logging.getLogger(__name__)


@final
class WireMessage:
    """One inbound wire frame, read field by field at the daemon boundary.

    Every reader treats an absent field and JSON null alike, and rejects a
    present value of the wrong type rather than coercing it, so a malformed
    frame fails at the boundary instead of reaching a handler.
    """

    __slots__ = ("_msg",)

    _msg: dict[str, object]

    def __new__(cls, msg: dict[str, object]) -> Self:
        self = super().__new__(cls)
        self._msg = msg
        return self

    def optional_float(self, key: str) -> float | None:  # None: field absent
        """Return the field as a float, or None when it is absent."""
        raw = self._msg.get(key)
        if raw is None:
            return None
        return float(str(raw))

    def optional_int(self, key: str) -> int | None:  # None: field absent
        """Return the field as an int, or None when it is absent."""
        raw = self._msg.get(key)
        if raw is None:
            return None
        return int(str(raw))

    def optional_str(self, key: str) -> str | None:  # None: field absent or ""
        """Return a string field, collapsing an explicit ``""`` to absence.

        A present non-string -- a number, bool, list -- is a malformed frame,
        not a stringifiable value: reject it rather than coerce
        (``null`` -> ``"None"``) and let a bogus ref/album/part/prompt reach a
        handler.
        """
        raw = self._msg.get(key)
        if raw is None:
            return None
        return self._string(raw, key) or None

    def present_str(self, key: str) -> str | None:  # None: field absent
        """Return a string field, keeping an explicit ``""`` distinct from absence.

        For a caller that must tell an absent field (a default applies, e.g.
        content-addressing) from an explicit empty one (a value to reject
        downstream).
        """
        raw = self._msg.get(key)
        if raw is None:
            return None
        return self._string(raw, key)

    def required_str(self, key: str) -> str:
        """Return a string field; an absent field or JSON null yields ``""``.

        The caller applies its own empty-value contract (e.g. an "empty text"
        rejection). A present non-string is rejected rather than coerced
        (``123`` -> ``"123"``).
        """
        raw = self._msg.get(key)
        if raw is None:
            return ""
        return self._string(raw, key)

    @staticmethod
    def _string(raw: object, key: str) -> str:
        """Return ``raw`` narrowed to ``str``, or raise if it is not a string."""
        if not isinstance(raw, str):
            detail = f"{key} must be a string, got {type(raw).__name__}"
            raise ValueError(detail)
        return raw


async def safe_send(websocket: WebSocket, payload: dict[str, object]) -> bool:
    """Send *payload* as JSON; return True if delivered, False if the peer had gone.

    A client that closes before or during a reply must end the request quietly,
    not surface as a traceback through the router's broad ``except``. Both drop
    paths are debug-logged with the frame's type/id so an operator grepping the
    log can tell WHICH request lost its reply -- a normal disconnect is not an
    error, so it stays at debug, but it carries correlation context.
    ``WebSocketDisconnect`` is the expected closed-client signal; a
    ``RuntimeError`` from a send on an already-closed socket also carries the
    underlying cause. The bool return lets a caller skip work once the peer is
    gone.
    """
    try:
        await websocket.send_json(payload)
    except WebSocketDisconnect:
        logger.debug("dropped %s reply: client gone", _frame_context(payload))
        return False
    except RuntimeError as exc:
        logger.debug(
            "dropped %s reply: client closed? %s", _frame_context(payload), exc
        )
        return False
    return True


def _frame_context(payload: dict[str, object]) -> str:
    """Return a short 'type id=... ref=...' tag identifying a wire frame for logs."""
    kind = payload.get("type") or payload.get("op") or "frame"
    ids = " ".join(
        f"{key}={payload[key]!r}" for key in ("id", "ref", "name") if payload.get(key)
    )
    return f"{kind} {ids}".rstrip()
