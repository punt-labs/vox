"""What the session is told about the context voxd gave its call."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Final, Self, final

if TYPE_CHECKING:
    from punt_vox.cli.commands.voice_call_status import CallStatusView

__all__ = ["ContextNotice"]

_NO_HOOKS: Final = "voxd holds no hook context for this session"
_NOTHING: Final = "the session has nothing to continue yet"


@final
class ContextNotice:
    """One line saying whether a session call knows the session's thread.

    Only a call placed with a session ID prints it.

    The session reads it after the call ends: when it says none, the call knew
    nothing of the session, and the session says so once.
    """

    __slots__ = ("_mode",)
    _mode: str  # A call context mode: ``session`` or ``fresh:<reason>``.
    _NONE: ClassVar[dict[str, str]] = {
        "fresh:no-context": _NO_HOOKS,
        "fresh:no-goal": _NOTHING,
    }

    def __new__(cls, mode: str) -> Self:
        """Wrap the mode voxd reported."""
        self = super().__new__(cls)
        self._mode = mode
        return self

    @classmethod
    def of(cls, fields: dict[str, object], status: CallStatusView) -> str:
        """Return the call's line; empty when ``fields`` name no session."""
        return cls(status.context).line() if "session_id" in fields else ""

    def line(self) -> str:
        """Return the one line to print."""
        if self._mode == "session":
            return "context: this session"
        reason = self._NONE.get(self._mode, f"voxd reported {self._mode}")
        return f"context: none ({reason})"
