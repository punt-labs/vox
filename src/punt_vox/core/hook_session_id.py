"""The session ID a hook event or a call names: one rule for both sides."""

from __future__ import annotations

from typing import Final, Self, final

__all__ = ["SessionId"]

_MAX_CHARS: Final = 256


@final
class SessionId:
    """A Claude Code session ID as voxd receives it, not yet trusted."""

    __slots__ = ("_value",)
    _value: object

    def __new__(cls, value: object) -> Self:
        """Wrap *value*, the raw ``session_id`` field from the wire."""
        self = super().__new__(cls)
        self._value = value
        return self

    def require(self, where: str) -> str:
        """Return the ID, or raise naming ``where`` when it is not usable.

        Raises:
            ValueError: When it is not a string, is blank, or is over 256
                characters.
        """
        value = self._value
        if not isinstance(value, str) or not value.strip() or len(value) > _MAX_CHARS:
            raise ValueError(f"{where} requires a valid session_id")
        return value
