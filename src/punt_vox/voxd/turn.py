"""Whether a queued item reached the output or a voice call dropped it first."""

from __future__ import annotations

import asyncio
from typing import Final, Literal, Self

__all__ = ["ACK_S", "Turn", "TurnKind"]

type TurnKind = Literal["chime", "speech"]

# How long a client waits to hear that its queued audio holds the output. A
# chime or a sentence may queue behind a long recording, so the daemon says
# "playing" at the latest when this passes. Each deadline is well inside the
# client's own timeout for that request (chime 5 s; synthesis 30 s, synthesis
# time included), so a backlog cannot read as an unreachable daemon.
ACK_S: Final[dict[TurnKind, float]] = {"chime": 1.5, "speech": 10.0}


class Turn:
    """One item's wait for the output, settled once as held or dropped."""

    __slots__ = ("_held", "_settled")

    _held: bool
    _settled: asyncio.Event

    def __new__(cls) -> Self:
        """Create a turn that has not yet been settled."""
        self = super().__new__(cls)
        self._held = True
        self._settled = asyncio.Event()
        return self

    async def wait(self, kind: TurnKind) -> bool:
        """Wait up to the deadline for ``kind``; return False if a call dropped it.

        An item still waiting at the deadline is not a drop, so the answer is
        True: a client behind a long backlog is told "playing" in time, and a
        drop that comes later is the daemon's to log.
        """
        try:
            await asyncio.wait_for(self._settled.wait(), ACK_S[kind])
        except TimeoutError:
            return True
        return self._held

    @property
    def dropped(self) -> bool:
        """Return whether a voice call dropped the item before it played."""
        return self._settled.is_set() and not self._held

    def begin(self) -> None:
        """Record that the item holds the output; a settled turn is unchanged."""
        self._settle(held=True)

    def refuse(self) -> None:
        """Record that a voice call dropped the item; a settled turn is unchanged."""
        self._settle(held=False)

    def _settle(self, *, held: bool) -> None:
        if not self._settled.is_set():
            self._held = held
            self._settled.set()
