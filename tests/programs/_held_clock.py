"""A monotonic clock that stands still until a test moves it."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    import pytest

__all__ = ["HeldClock", "run_ready_tasks"]

_STEP_SECONDS = 0.25
"""A power of two, so that adding it up is exact."""


async def run_ready_tasks() -> None:
    """Let every task go on that does not wait for time to pass."""
    for _ in range(40):
        await asyncio.sleep(0)


@final
class HeldClock:
    """Stands in for ``time.monotonic``, which the event loop's timers read too.

    However long the machine takes over a test, no time passes in it.
    """

    __slots__ = ("_now",)
    _now: float

    def __new__(cls, monkeypatch: pytest.MonkeyPatch) -> Self:
        self = super().__new__(cls)
        self._now = 1000.0
        monkeypatch.setattr(time, "monotonic", lambda: self._now)
        return self

    @property
    def now(self) -> float:
        return self._now

    async def advance(self, seconds: float) -> None:
        """Let *seconds* pass, a multiple of a quarter, and every timer due in them."""
        await run_ready_tasks()  # what they wait for begins now, not a step later
        for _ in range(round(seconds / _STEP_SECONDS)):
            self._now += _STEP_SECONDS
            await run_ready_tasks()
