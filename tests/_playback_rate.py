"""How fast something played, from two readings that each took time to get.

A reading holds for some moment between the question and the answer, and nobody
knows which. So two readings give a shortest and a longest time played, not one time.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Reading", "Stretch"]


@dataclass(frozen=True, slots=True)
class Reading:
    """A position in seconds, and the clock before and after it was read."""

    asked: float
    position: float
    answered: float


@dataclass(frozen=True, slots=True)
class Stretch:
    """What played between two readings, each of them off by up to ``margin / 2``."""

    first: Reading
    last: Reading
    margin: float

    def _least(self, speed: float) -> float:
        """Return the least that playing at ``speed`` can have gained."""
        return speed * (self.last.asked - self.first.answered) - self.margin

    def _most(self, speed: float) -> float:
        """Return the most that playing at ``speed`` can have gained."""
        return speed * (self.last.answered - self.first.asked) + self.margin

    def fits(self, speed: float) -> bool:
        """Return whether the position moved as it does at ``speed``."""
        gained = self.last.position - self.first.position
        return self._least(speed) <= gained <= self._most(speed)

    def tells_apart(self, slow: float, fast: float) -> bool:
        """Return whether no position fits both speeds; slow readings leave some."""
        return self._most(slow) < self._least(fast)
