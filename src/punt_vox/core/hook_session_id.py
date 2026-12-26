"""The session ID a hook event or a call names: one rule for both sides."""

from __future__ import annotations

from typing import Final

__all__ = ["require_session_id"]

_MAX_CHARS: Final = 256


def require_session_id(value: object, where: str) -> str:
    """Return *value*, a raw ``session_id`` from the wire, once it is usable.

    Raises:
        ValueError: When it is not a string, is blank, or is over 256
            characters. The message names *where* it came from.
    """
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_CHARS:
        raise ValueError(f"{where} requires a valid session_id")
    return value
