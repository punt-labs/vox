"""An exception rendered for a log line: its type and its escaped message."""

from __future__ import annotations

from typing import Self, final

from punt_vox.log_sanitize import SANITIZER

__all__ = ["EscapedError"]


@final
class EscapedError:
    """Render an exception as ``Type: message`` on one line, only when logged.

    Never the repr: an encoding error's repr quotes the value it could not
    encode, which can be the API key. The message is escaped onto one line
    because it can carry caller text, such as a voice name, and a raw newline
    there would forge a log record. ``str()`` runs at format time, inside
    logging, whose error handler absorbs an exception whose ``__str__`` raises.
    """

    __slots__ = ("_error",)
    _error: BaseException

    def __new__(cls, error: BaseException) -> Self:
        """Wrap *error* for a log argument."""
        self = super().__new__(cls)
        self._error = error
        return self

    def __str__(self) -> str:
        return f"{type(self._error).__name__}: {SANITIZER.escape(str(self._error))}"

    def __repr__(self) -> str:
        return f"EscapedError({type(self._error).__name__})"
