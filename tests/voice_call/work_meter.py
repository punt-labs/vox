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
    cannot. Only Python-level work is counted: the regex engine runs inside one
    C call, so a backtracking pattern is invisible here and is guarded by the
    CPU-time test in ``test_brief_screen``.
    """

    __slots__ = ("_count", "_tool")

    # ``sys.monitoring`` has six tool ids, shared with profilers, debuggers and
    # coverage, so the meter takes whichever is free instead of a fixed one.
    _TOOL_IDS: tuple[int, ...] = tuple(range(6))
    _EVENT: int = sys.monitoring.events.INSTRUCTION

    _count: int
    _tool: int

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._count = 0
        self._tool = -1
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
        self._tool = self._claim_free_tool()
        try:
            monitoring.register_callback(self._tool, self._EVENT, self._tick)
            monitoring.set_events(self._tool, self._EVENT)
        except BaseException:
            self._release()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._release()

    @classmethod
    def _claim_free_tool(cls) -> int:
        """Claim the first free ``sys.monitoring`` tool id, or say who holds them."""
        monitoring = sys.monitoring
        for tool in cls._TOOL_IDS:
            if monitoring.get_tool(tool) is None:
                monitoring.use_tool_id(tool, "work-meter")
                return tool
        holders = ", ".join(str(monitoring.get_tool(tool)) for tool in cls._TOOL_IDS)
        msg = f"every sys.monitoring tool id is taken (a profiler?): {holders}"
        raise RuntimeError(msg)

    def _release(self) -> None:
        """Stop counting and free the tool id, whatever has been set up so far."""
        monitoring = sys.monitoring
        try:
            monitoring.set_events(self._tool, 0)
            monitoring.register_callback(self._tool, self._EVENT, None)
        finally:
            monitoring.free_tool_id(self._tool)

    def _tick(self, code: CodeType, offset: int) -> None:
        self._count += 1
