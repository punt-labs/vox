"""An exception rendered for a log line: its type and its escaped message."""

from __future__ import annotations

import traceback
from typing import Self, final

from punt_vox.core.log_sanitize import SANITIZER

__all__ = ["EscapedError"]


@final
class EscapedError:
    """Render an exception as ``Type: message`` on one line, only when logged.

    Never the repr: an encoding error's repr quotes the value it could not
    encode, which can be the API key. The rendering is escaped onto one line
    because the message can carry caller text, such as a voice name, and a raw
    newline there would forge a log record. ``traceback`` does the rendering,
    so an exception whose ``__str__`` raises still logs its type, with
    ``<exception str() failed>`` in place of the message, instead of losing
    the record.
    """

    __slots__ = ("_error",)
    _error: BaseException

    def __new__(cls, error: BaseException) -> Self:
        """Wrap *error* for a log argument."""
        self = super().__new__(cls)
        self._error = error
        return self

    def __str__(self) -> str:
        rendered = "".join(traceback.format_exception_only(self._error))
        return SANITIZER.escape(rendered.rstrip("\n"))

    def __repr__(self) -> str:
        return f"EscapedError({type(self._error).__name__})"
