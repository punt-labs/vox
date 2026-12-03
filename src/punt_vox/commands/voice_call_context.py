"""What the session is told about the context voxd gave its call."""

from __future__ import annotations

from typing import ClassVar, Final, Self, final

__all__ = ["ContextNotice"]

_NOT_PLACED: Final = "the call was not placed from a session"
_NO_HOOKS: Final = "voxd holds no hook context for this session"
_NOTHING: Final = "the session has nothing to continue yet"


@final
class ContextNotice:
    """One line saying whether the call knows the session's thread.

    The session reads it after the call ends: when it says none, the call knew
    nothing of the session, and the session says so once.
    """

    __slots__ = ("_mode",)
    _mode: str  # A call context mode: ``session`` or ``fresh:<reason>``.
    _NONE: ClassVar[dict[str, str]] = {
        "fresh:no-session-id": _NOT_PLACED,
        "fresh:no-context": _NO_HOOKS,
        "fresh:no-goal": _NOTHING,
    }

    def __new__(cls, mode: str) -> Self:
        """Wrap the mode voxd reported."""
        self = super().__new__(cls)
        self._mode = mode
        return self

    def line(self) -> str:
        """Return the one line to print."""
        if self._mode == "session":
            return "context: this session"
        reason = self._NONE.get(self._mode, f"voxd reported {self._mode}")
        return f"context: none ({reason})"
