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

    __slots__ = ("_commands", "_limit", "_prompts", "_replies")
    _commands: set[int]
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
        self._commands = set()
        self._prompts = {}
        self._replies = {}
        return self

    def prompt(self, sequence: int, text: str) -> None:
        """Record a submitted prompt; the first one seen for a sequence stands."""
        if self._limit:
            self._prompts.setdefault(sequence, text)
            self._trim()

    def command(self, sequence: int) -> None:
        """Record a slash command: it is no exchange, but its reply is not another's."""
        if self._limit:
            self._commands.add(sequence)
            self._trim()

    def reply(self, sequence: int, text: str) -> None:
        """Record an assistant reply to be paired with the prompt before it."""
        if self._limit:
            self._replies[sequence] = text
            self._trim()

    def recent(self) -> tuple[Exchange, ...]:
        """Return the retained exchanges, oldest first."""
        order = sorted(self._prompts.keys() | self._commands)
        answers = self._answers(order)
        return tuple(
            Exchange(self._prompts[s], answers.get(s, ""))
            for s in order
            if s in self._prompts
        )

    def _answers(self, order: list[int]) -> dict[int, str]:
        """Pair each reply with the newest prompt or command before it."""
        answers: dict[int, str] = {}
        for sequence in sorted(self._replies):
            at = bisect_left(order, sequence) - 1
            if at >= 0:  # A command's reply is kept under the command, then unread.
                answers[order[at]] = self._replies[sequence]
        return answers

    def _trim(self) -> None:
        while len(self._prompts) > self._limit:
            del self._prompts[min(self._prompts)]
        if self._prompts:
            self._forget_before(min(self._prompts))
        room = self._limit * _REPLIES_PER_EXCHANGE
        while len(self._replies) > room:
            del self._replies[min(self._replies)]
        while len(self._commands) > room:
            self._commands.remove(min(self._commands))

    def _forget_before(self, oldest: int) -> None:
        """Drop the replies and commands older than the oldest retained prompt."""
        self._replies = {s: t for s, t in self._replies.items() if s >= oldest}
        self._commands = {s for s in self._commands if s > oldest}
