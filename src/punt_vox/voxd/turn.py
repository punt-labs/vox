"""Whether a queued item reached the output or a voice call dropped it first."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final, Literal, Self

if TYPE_CHECKING:
    from punt_vox.voxd.call_line import Admission

__all__ = ["ACK_S", "Turn"]

type TurnKind = Literal["chime", "speech"]
type TurnState = Literal["held", "dropped", "pending"]

# How long, counted from the request's receipt, a client waits to hear that its
# queued audio holds the output. A chime or a sentence may queue behind a long
# recording, so the daemon answers "queued" when the time is up. Each budget is
# inside the client's own timeout for that request (chime 5 s; synthesis 30 s,
# synthesis time included), so a backlog cannot read as an unreachable daemon.
ACK_S: Final[dict[TurnKind, float]] = {"chime": 1.5, "speech": 20.0}

_SETTLED: Final[dict[bool, TurnState]] = {True: "held", False: "dropped"}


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

    async def wait(self, kind: TurnKind, admission: Admission) -> TurnState:
        """Wait for the budget ``kind`` has left since ``admission``; say what came.

        "held": the item holds the output. "dropped": a call took it first.
        "pending": the budget ran out with the item still queued, which is
        neither, so the client is told it was accepted, not that it plays.
        """
        try:
            await asyncio.wait_for(
                self._settled.wait(), admission.remaining(ACK_S[kind])
            )
        except TimeoutError:
            return "pending"
        return _SETTLED[self._held]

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
