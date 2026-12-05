"""The session ID a hook event or a call names: one rule for both sides."""

from __future__ import annotations

from typing import Final, final

__all__ = ["SessionId"]

_MAX_CHARS: Final = 256


@final
class SessionId:
    """Validate a Claude Code session ID where voxd receives it."""

    __slots__ = ()

    @staticmethod
    def require(value: object, where: str) -> str:
        """Return the ID, or raise naming ``where`` when it is not usable.

        Raises:
            ValueError: When it is not a string, is blank, or is over 256
                characters.
        """
        if not isinstance(value, str) or not value.strip() or len(value) > _MAX_CHARS:
            raise ValueError(f"{where} requires a valid session_id")
        return value
