"""The call ID a wire request names, or asks the daemon to choose."""

from __future__ import annotations

import uuid
from typing import Self, final

__all__ = ["CallId"]


@final
class CallId:
    """Read a request's ``call_id`` without treating a malformed one as absent."""

    __slots__ = ("_msg",)
    _msg: dict[str, object]

    def __new__(cls, msg: dict[str, object]) -> Self:
        """Create the reader for one wire request ``msg``."""
        self = super().__new__(cls)
        self._msg = msg
        return self

    def requested(self) -> uuid.UUID | None:
        """Return the named ID; None when the request leaves the choice open.

        Raises:
            ValueError: When a scoped request names no ID, or an ID is not a UUID.
        """
        msg = self._msg
        if "call_id" not in msg:
            if msg.get("type") in ("call_start_scoped", "call_stop_scoped"):
                raise ValueError("call_id is required for a scoped request")
            if msg.get("type") == "call_handoff":
                raise ValueError("call_id is required to read a handoff")
            return None
        value = msg["call_id"]
        if not isinstance(value, str):
            raise ValueError("call_id must be a UUID string")
        try:
            return uuid.UUID(value)
        except ValueError:
            raise ValueError("call_id must be a UUID string") from None

    def required(self) -> uuid.UUID:
        """Return the ID a request must name.

        Raises:
            ValueError: When the request names no ID, or a malformed one.
        """
        call_id = self.requested()
        if call_id is None:  # Unreachable for the types requested() refuses.
            raise ValueError(f"call_id is required for {self._msg.get('type')}")
        return call_id

    def for_start(self) -> uuid.UUID:
        """Return the ID a call_start names, or a fresh one.

        Raises:
            ValueError: When a scoped start names no ID, or a malformed one.
        """
        named = self.requested()  # refuses a scoped start that names none
        return named if "call_id" in self._msg and named else uuid.uuid4()
