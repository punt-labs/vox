"""The call ID a wire request names."""

from __future__ import annotations

import uuid

__all__ = ["required_call_id"]


def required_call_id(msg: dict[str, object]) -> uuid.UUID:
    """Return the ID ``msg`` names; a malformed one is never treated as absent.

    Raises:
        ValueError: When the request names no ID, or one that is not a UUID.
    """
    if "call_id" not in msg:
        raise ValueError(f"call_id is required for {msg.get('type')}")
    value = msg["call_id"]
    if not isinstance(value, str):
        raise ValueError("call_id must be a UUID string")
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ValueError("call_id must be a UUID string") from None
