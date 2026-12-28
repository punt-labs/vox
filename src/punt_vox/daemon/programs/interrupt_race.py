"""Race a load's ended-future against a control interrupt.

``InterruptRace`` decides how a playing part *stopped* and returns a
:class:`TrackEnd`: a user interrupt (skip / off / play-a-part / switch) wins
outright; otherwise the load's ended-future resolved with an
:class:`~punt_vox.core.types.programs.mpv_event.EndFileReason` -- ``eof`` (advance),
``error`` (a bad file the loop records then advances past), or the synthetic
``crashed`` (mpv died; the loop replays the current part). The ended-future
always resolves with a *result*, never an exception -- a crash resolves it with
``crashed`` -- so the race never has to retrieve a raised awaitable. The loop
also waits here for a pause or a backoff to end, which an interrupt must cut
short the same way. :class:`~punt_vox.daemon.programs.loop.ProgramLoop` decides
*what to do*; the race mechanics are owned here.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Literal, Self, final

from punt_vox.daemon.programs.track_end import TrackEnd

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from punt_vox.daemon.programs.player import PlayHandle

__all__ = ["InterruptRace"]


@final
class InterruptRace:
    """Settle how a part stopped: a control interrupt, or the load's end reason."""

    __slots__ = ("_interrupt",)
    _interrupt: asyncio.Event

    def __new__(cls, interrupt: asyncio.Event) -> Self:
        """Create an interrupt race."""
        self = super().__new__(cls)
        self._interrupt = interrupt
        return self

    async def settle(self, handle: PlayHandle) -> TrackEnd:
        """Return the :class:`TrackEnd` describing how ``handle``'s load stopped.

        The load's end and the interrupt race; whichever completes first decides.
        A resolved ended-future wins with its reason (a real end, even ``crashed``,
        is authoritative); otherwise the interrupt won and the loop does not
        advance.
        """
        ended = asyncio.ensure_future(handle.ended())
        if await self._beats_interrupt(ended):
            return TrackEnd(interrupted=False, reason=ended.result())
        return TrackEnd(interrupted=True, reason=None)

    async def wait_for(self, wait: Awaitable[object]) -> None:
        """Block until ``wait`` completes or a control interrupt lands."""
        task = asyncio.ensure_future(wait)
        if await self._beats_interrupt(task):
            task.result()  # raise what the wait raised, never swallow it

    async def _beats_interrupt[T](self, task: asyncio.Future[T]) -> bool:
        """Return whether ``task`` finished, rather than the interrupt alone.

        Both waits are cancelled on the way out, so neither outlives the race,
        even when the loop itself is cancelled at shutdown.
        """
        interrupt = asyncio.ensure_future(self._interrupt.wait())
        waits: set[asyncio.Future[T] | asyncio.Future[Literal[True]]]
        waits = {task, interrupt}
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            return task.done()
        finally:
            task.cancel()
            interrupt.cancel()
