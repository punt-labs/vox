"""Poll for a handoff to be sealed, for a bounded time."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from punt_vox.commands.voice_call_control import CallControl
    from punt_vox.commands.voice_call_status import CallStatusView

__all__ = ["SealWait"]


@final
class SealWait:
    """Re-read a reply every ``poll_s`` until it is final or ``bound_s`` has passed.

    Time is counted in sleeps, not read from a clock, so the bound holds
    however long each read takes: a slow daemon is not waited on twice.
    """

    __slots__ = ("_bound_s", "_poll_s")
    _bound_s: float
    _poll_s: float

    def __new__(cls, bound_s: float, poll_s: float) -> Self:
        """Wait at most *bound_s* seconds, reading every *poll_s*."""
        self = super().__new__(cls)
        self._bound_s, self._poll_s = bound_s, poll_s
        return self

    @classmethod
    def after_end(cls) -> Self:
        """Wait up to 10 s after a call ends: the seal normally follows at once."""
        return cls(10.0, 0.1)

    @classmethod
    def while_running(cls) -> Self:
        """Wait up to 30 s for a running call to end and seal its handoff."""
        return cls(30.0, 0.5)

    async def ended(self, control: CallControl, call: CallStatusView) -> CallStatusView:
        """Return *call*'s status once its handoff is sealed or the bound passed.

        A call that is still running, or had no brief, is returned as it is.
        When another call replaces it, *call* is returned: that call's status
        is not this one's.
        """
        if call.running:
            return call

        async def again() -> CallStatusView:
            return await control.request("status")

        latest = await self.until(
            call,
            again,
            lambda v: (
                v.call_id != call.call_id or v.handoff is None or v.handoff.sealed
            ),
        )
        return latest if latest.call_id == call.call_id else call

    async def until[T](
        self,
        first: T,
        read: Callable[[], Awaitable[T]],
        final: Callable[[T], bool],
    ) -> T:
        """Return *first*, or the first later read that is *final*, else the last."""
        latest, waited = first, 0.0
        while not final(latest) and waited < self._bound_s:
            await asyncio.sleep(self._poll_s)
            waited += self._poll_s
            latest = await read()
        return latest
