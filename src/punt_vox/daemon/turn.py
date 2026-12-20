"""Whether a queued item reached the output or a voice call dropped it first."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final, Literal, Self

if TYPE_CHECKING:
    from punt_vox.daemon.call_line import Admission

__all__ = ["ACK_S", "Turn"]

type TurnKind = Literal["chime", "speech"]
type TurnState = Literal["held", "dropped", "failed", "pending"]

# How long, counted from the request's receipt, a client waits to hear that its
# queued audio holds the output. A chime or a sentence may queue behind a long
# recording, so the daemon answers "queued" when the time is up. Each budget is
# inside the client's own timeout for that request (chime 5 s; synthesis 30 s,
# synthesis time included), so a backlog cannot read as an unreachable daemon.
ACK_S: Final[dict[TurnKind, float]] = {"chime": 1.5, "speech": 20.0}


class Turn:
    """One item's wait for the output, settled once: held, dropped or failed."""

    __slots__ = ("_outcome", "_settled")

    _outcome: TurnState
    _settled: asyncio.Event

    def __new__(cls) -> Self:
        """Create a turn that has not yet been settled."""
        self = super().__new__(cls)
        self._outcome = "pending"
        self._settled = asyncio.Event()
        return self

    async def wait(self, kind: TurnKind, admission: Admission) -> TurnState:
        """Wait for the budget ``kind`` has left since ``admission``; say what came.

        "held": the item holds the output. "dropped": a call took it first.
        "failed": it ended without ever reaching the player. "pending": the
        budget ran out with the item still queued, which is none of those, so
        the client is told it was accepted, not that it plays.
        """
        try:
            await asyncio.wait_for(
                self._settled.wait(), admission.remaining(ACK_S[kind])
            )
        except TimeoutError:
            return "pending"
        return self._outcome

    @property
    def outcome(self) -> TurnState:
        """Return how the turn settled, or "pending" while it has not."""
        return self._outcome

    def settle(self, outcome: TurnState) -> None:
        """Record how the turn ended; a settled turn is unchanged.

        "held": the item holds the output. "dropped": a voice call took it first.
        "failed": it ended without ever reaching the player.
        """
        if not self._settled.is_set():
            self._outcome = outcome
            self._settled.set()
