"""Cancellable Lux retry schedules, scoped to one listener or subsystem."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Self, final


@final
class HubBackoff:
    """Double the delay after each fault, saturating before arithmetic can grow."""

    __slots__ = ("_delay", "_initial")
    _initial: float
    _delay: float

    def __new__(cls, initial: float) -> Self:
        """Start a fresh schedule for one independent operation."""
        self = super().__new__(cls)
        self._initial = min(initial, 30.0)
        self.reset()
        return self

    def reset(self) -> None:
        """End the outage on recovery."""
        self._delay = self._initial

    def next_delay(self) -> float:
        """Return this fault's delay and prepare the next one."""
        delay = self._delay
        self._delay = min(30.0, 2 * delay)
        return delay

    def after_run(self, elapsed: float) -> float:
        """Treat a full lease without a fatal crash as a recovered supervisor."""
        if elapsed >= 30:
            self.reset()
        return self.next_delay()


@final
class MenuRetry:
    """Restore one identity's fixed callback slot without blocking hub keepalives.

    Only the menu declaration is repeatable. A click, scene, preference write
    or playback command must never be queued here. A new handshake supersedes
    any retry remaining from the previous one.
    """

    __slots__ = ("_pending",)
    _pending: asyncio.Task[None] | None

    def __new__(cls) -> Self:
        """Start without a pending registration."""
        self = super().__new__(cls)
        self._pending = None
        return self

    async def connected(
        self, register: Callable[[], Awaitable[bool]], initial: float
    ) -> None:
        """Try immediately at handshake; defer further attempts to a single task."""
        await self.stop()
        if not await register():
            self._pending = asyncio.create_task(
                self._retry(register, HubBackoff(initial))
            )

    async def stop(self) -> None:
        """Retire this listener's retries before leaving or re-registering."""
        if (pending := self._pending) is not None:
            self._pending = None
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    @staticmethod
    async def _retry(
        register: Callable[[], Awaitable[bool]], schedule: HubBackoff
    ) -> None:
        while True:
            await asyncio.sleep(schedule.next_delay())
            if await register():
                return
