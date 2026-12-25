"""The call ID a wire request names."""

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

    def required(self) -> uuid.UUID:
        """Return the ID the request names.

        Raises:
            ValueError: When the request names no ID, or one that is not a UUID.
        """
        if "call_id" not in self._msg:
            raise ValueError(f"call_id is required for {self._msg.get('type')}")
        value = self._msg["call_id"]
        if not isinstance(value, str):
            raise ValueError("call_id must be a UUID string")
        try:
            return uuid.UUID(value)
        except ValueError:
            raise ValueError("call_id must be a UUID string") from None
