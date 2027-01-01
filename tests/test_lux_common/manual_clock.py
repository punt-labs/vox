"""A clock a test moves by hand, standing in for the event loop's timers."""

from __future__ import annotations

import asyncio
from contextvars import copy_context
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

__all__ = ["ManualClock", "settle"]


async def settle() -> None:
    """Let every task that can go on without waiting for time do so."""
    for _ in range(50):
        await asyncio.sleep(0)


@final
class _Timer:
    """One call that waits for its time, as ``loop.call_later`` returns it."""

    def __init__(self, due: float, call: Callable[[], None]) -> None:
        self.due = due
        # As the event loop does, run it in the context of whoever asked for it.
        self._call, self._context = call, copy_context()
        self.is_cancelled = False

    def cancel(self) -> None:
        self.is_cancelled = True

    def call(self) -> None:
        self._context.run(self._call)


@final
class ManualClock:
    """The running loop's ``call_later``, whose time passes only in :meth:`advance`."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._now = 0.0
        self._timers: list[_Timer] = []
        # Every delay asked for, in order.
        self.delays: list[float] = []
        monkeypatch.setattr(asyncio.get_running_loop(), "call_later", self._call_later)

    @property
    def is_idle(self) -> bool:
        """Return whether nothing waits for its time."""
        return all(timer.is_cancelled for timer in self._timers)

    async def advance(self, seconds: float) -> None:
        """Let ``seconds`` pass, making each call that falls due in its turn."""
        end = self._now + seconds
        while due := [t for t in self._timers if not t.is_cancelled and t.due <= end]:
            timer = min(due, key=lambda t: t.due)
            self._timers.remove(timer)
            self._now = timer.due
            timer.call()
            await settle()
        self._now = end

    def _call_later(self, delay: float, call: Callable[[], None]) -> _Timer:
        self.delays.append(delay)
        timer = _Timer(self._now + delay, call)
        self._timers.append(timer)
        return timer
