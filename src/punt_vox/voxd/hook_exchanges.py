"""A bounded window of a session's last exchanges, ordered by sender sequence."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from typing import Final, Self, final

__all__ = ["DEFAULT_EXCHANGES", "MAX_EXCHANGES", "Exchange", "HookExchanges"]

DEFAULT_EXCHANGES: Final = 10  # What a call is given when the setting is absent.
MAX_EXCHANGES: Final = 100
_REPLIES_PER_EXCHANGE: Final = 4  # A turn can Stop more than once; keep the newest.


@dataclass(frozen=True, slots=True)
class Exchange:
    """One user prompt and the assistant reply that followed it."""

    prompt: str
    reply: str  # Empty while the session has not answered yet.


@final
class HookExchanges:
    """Keep the last ``limit`` exchanges of one session, in memory only.

    A prompt and a reply arrive as separate hook events, possibly out of order,
    so each is stored under its sender sequence and paired when read: a reply
    belongs to the newest prompt before it.
    """

    __slots__ = ("_limit", "_prompts", "_replies")
    _limit: int
    _prompts: dict[int, str]
    _replies: dict[int, str]

    def __new__(cls, limit: int = DEFAULT_EXCHANGES) -> Self:
        """Bound the window at ``limit`` exchanges.

        Raises:
            ValueError: When ``limit`` is outside 0 to ``MAX_EXCHANGES``.
        """
        if not 0 <= limit <= MAX_EXCHANGES:
            raise ValueError(f"exchange limit must be between 0 and {MAX_EXCHANGES}")
        self = super().__new__(cls)
        self._limit = limit
        self._prompts = {}
        self._replies = {}
        return self

    def prompt(self, sequence: int, text: str) -> None:
        """Record a submitted prompt; the first one seen for a sequence stands."""
        if self._limit:
            self._prompts.setdefault(sequence, text)
            self._trim()

    def reply(self, sequence: int, text: str) -> None:
        """Record an assistant reply to be paired with the prompt before it."""
        if self._limit:
            self._replies[sequence] = text
            self._trim()

    def recent(self) -> tuple[Exchange, ...]:
        """Return the retained exchanges, oldest first."""
        order = sorted(self._prompts)
        answers: dict[int, str] = {}
        for sequence in sorted(self._replies):
            at = bisect_left(order, sequence) - 1
            if at >= 0:
                answers[order[at]] = self._replies[sequence]
        return tuple(Exchange(self._prompts[s], answers.get(s, "")) for s in order)

    def _trim(self) -> None:
        while len(self._prompts) > self._limit:
            del self._prompts[min(self._prompts)]
        if self._prompts:
            oldest = min(self._prompts)
            for sequence in [s for s in self._replies if s < oldest]:
                del self._replies[sequence]
        while len(self._replies) > self._limit * _REPLIES_PER_EXCHANGE:
            del self._replies[min(self._replies)]
