"""Count the bytecode instructions Python runs, a measure of work no load can skew."""

from __future__ import annotations

import sys
from collections.abc import Callable
from types import CodeType, TracebackType
from typing import Self, final

__all__ = ["WorkMeter"]


@final
class WorkMeter:
    """Count the Python bytecode instructions run inside a ``with`` block.

    The same code on the same input runs the same instructions however busy
    the host is, so the count can be compared across input sizes where a clock
    cannot. Work done inside the regex engine is one C call and is not counted.
    """

    __slots__ = ("_count",)

    _TOOL: int = sys.monitoring.PROFILER_ID
    _EVENT: int = sys.monitoring.events.INSTRUCTION

    _count: int

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._count = 0
        return self

    @property
    def instructions(self) -> int:
        """Return the instructions counted so far."""
        return self._count

    @classmethod
    def measure(cls, work: Callable[[], object]) -> int:
        """Run ``work`` once and return the instructions it took."""
        with (meter := cls()):
            work()
        return meter.instructions

    def __enter__(self) -> Self:
        monitoring = sys.monitoring
        monitoring.use_tool_id(self._TOOL, "work-meter")
        monitoring.register_callback(self._TOOL, self._EVENT, self._tick)
        monitoring.set_events(self._TOOL, self._EVENT)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        monitoring = sys.monitoring
        monitoring.set_events(self._TOOL, 0)
        monitoring.register_callback(self._TOOL, self._EVENT, None)
        monitoring.free_tool_id(self._TOOL)

    def _tick(self, code: CodeType, offset: int) -> None:
        self._count += 1
