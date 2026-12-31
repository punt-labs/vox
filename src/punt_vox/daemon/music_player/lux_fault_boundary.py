"""Keep arbitrary exception values out of Lux boundary diagnostics."""

from __future__ import annotations

import logging
from pathlib import PurePath
from traceback import walk_tb
from types import TracebackType
from typing import Self, final


@final
class LuxFaultBoundary:
    """Suppress ordinary boundary faults with a fixed diagnostic, their type and place.

    A boundary kept for one operation after another logs a fault that comes again at
    DEBUG, until another fault, a success or :meth:`forget` comes in between.
    """

    __slots__ = ("_failed", "_last", "_level", "_logger", "_message")
    _failed: bool
    # The last operation's fault, empty after a success. Compared, never logged.
    _last: str
    _level: int
    _logger: logging.Logger
    _message: str

    def __new__(
        cls, logger: logging.Logger, message: str, level: int = logging.ERROR
    ) -> Self:
        """Bind a fixed diagnostic and severity, never exception text."""
        self = super().__new__(cls)
        self._logger = logger
        self._message = message
        self._level = level
        self._failed = False
        self._last = ""
        return self

    def __enter__(self) -> Self:
        """Start a fresh operation: an earlier fault no longer counts."""
        self._failed = False
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        if not isinstance(exc, Exception):
            if exc is None:
                self._last = ""
            return False
        self._failed = True
        level = logging.DEBUG if repr(exc) == self._last else self._level
        self._last = repr(exc)
        # The type and the place, never the message: that can hold private values.
        fault = type(exc).__name__ + self._place(traceback)
        self._logger.log(level, "[lux] %s (%s)", self._message, fault)
        return True

    # None: Python passes no traceback to a caller that calls __exit__ by hand.
    @staticmethod
    def _place(traceback: TracebackType | None) -> str:
        """Return the innermost line of Vox the fault came through, if there is one."""
        place = ""
        for frame, line in walk_tb(traceback):
            if str(frame.f_globals.get("__name__")).startswith("punt_vox."):
                code = frame.f_code
                place = (
                    f" at {PurePath(code.co_filename).name}:{line} in {code.co_name}"
                )
        return place

    def forget(self) -> None:
        """Log the next fault in full, even when it is the last one again."""
        self._last = ""

    def failed(self) -> bool:
        """Return whether this operation ended in a suppressed ordinary fault."""
        return self._failed
