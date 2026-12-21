"""One hook-reported text at the sender sequence it arrived with."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from typing import final

__all__ = ["Utterance"]


@final
@dataclass(frozen=True, slots=True)
class Utterance:
    """A prompt or reply's text, at the sender sequence it arrived with."""

    sequence: int
    text: str

    def keep_first(self, store: dict[int, str]) -> None:
        """Store the text under its sequence unless one is already there."""
        store.setdefault(self.sequence, self.text)

    def keep(self, store: dict[int, str]) -> None:
        """Store the text under its sequence, replacing any earlier one."""
        store[self.sequence] = self.text

    def opener(self, starts: list[int]) -> int | None:
        """Return the newest of the sorted ``starts`` before this, or None.

        None is the contract for an utterance that precedes every start.
        """
        at = bisect_left(starts, self.sequence) - 1
        return starts[at] if at >= 0 else None
