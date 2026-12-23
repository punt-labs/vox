"""A session's exchanges, ordered by sender sequence."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from .utterance import Utterance

__all__ = ["Exchange", "HookExchanges"]


@dataclass(frozen=True, slots=True)
class Exchange:
    """One user prompt and the assistant reply that followed it."""

    prompt: str
    reply: str  # Empty while the session has not answered yet.
    # The prompt's sender sequence: a stable position in the session. It is not
    # part of what makes two exchanges equal.
    sequence: int = field(default=0, compare=False)

    def cleaned(self, clean: Callable[[str], str]) -> Exchange:
        """Return the exchange with *clean* applied to the prompt and the reply."""
        return Exchange(clean(self.prompt), clean(self.reply), self.sequence)

    def item(self) -> dict[str, object]:
        """Return the exchange as one listed history item."""
        item: dict[str, object] = {"position": self.sequence, "user": self.prompt}
        if self.reply:
            item["assistant"] = self.reply
        return item


@final
class HookExchanges:
    """Keep every exchange of one session, whole.

    A prompt and a reply arrive as separate hook events, possibly out of order,
    so each is stored under its sender sequence and paired when read: a reply
    belongs to the newest prompt or command before it.
    """

    __slots__ = ("_commands", "_prompts", "_replies")
    _commands: dict[int, None]
    _prompts: dict[int, str]
    _replies: dict[int, str]

    def __new__(cls) -> Self:
        """Start with no prompts, commands or replies."""
        self = super().__new__(cls)
        self._commands = {}
        self._prompts = {}
        self._replies = {}
        return self

    def prompt(self, said: Utterance) -> None:
        """Record a submitted prompt; the first one seen for a sequence stands."""
        said.keep_first(self._prompts)

    def command(self, sequence: int) -> None:
        """Record a slash command: it is no exchange, and nobody reads its reply.

        The command is only a boundary, so a reply that follows it belongs to no
        exchange. Replies already stored after it are dropped here; later ones are
        dropped on arrival, so command replies never crowd out the real ones.
        """
        self._commands[sequence] = None
        self._drop_replies_after(sequence)

    def _drop_replies_after(self, command: int) -> None:
        """Drop the stored replies between ``command`` and the next turn's start."""
        end = min((s for s in self._starts() if s > command), default=math.inf)
        self._replies = {
            s: t for s, t in self._replies.items() if not command < s < end
        }

    def reply(self, said: Utterance) -> None:
        """Record an assistant reply to be paired with the prompt before it."""
        if said.opener(self._starts()) in self._commands:
            return  # A command's reply: the boundary is all that is kept.
        said.keep(self._replies)

    def settle(self, has_gap: Callable[[int, int], bool]) -> None:
        """Drop the replies that can never be read.

        Only the newest reply of a turn is read, so an older one is dropped when
        a newer reply of the same turn follows it. A prompt or command still in
        flight could start a turn between the two and claim the newer reply, which
        would leave the older one as its own turn's answer; ``has_gap(low, high)``
        says whether a sequence strictly between them has yet to arrive, and then
        the older reply stays until the gap closes.
        """
        starts = self._starts()
        ordered = sorted(self._replies)
        for older, newer in pairwise(ordered):
            same_turn = bisect_left(starts, older) == bisect_left(starts, newer)
            if same_turn and not has_gap(older, newer):
                del self._replies[older]

    def _starts(self) -> list[int]:
        """Return the sequences that begin a turn, prompts and commands, sorted."""
        return sorted(self._prompts.keys() | self._commands)

    def recent(self) -> tuple[Exchange, ...]:
        """Return the retained exchanges, oldest first."""
        order = self._starts()
        answers = self._answers(order)
        return tuple(
            Exchange(
                self._prompts[s],
                self._replies.get(answers.get(s, 0), ""),
                s,
            )
            for s in order
            if s in self._prompts
        )

    def _answers(self, order: list[int]) -> dict[int, int]:
        """Pair each start with the sequence of the newest reply after it."""
        answers: dict[int, int] = {}
        for sequence in sorted(self._replies):
            at = bisect_left(order, sequence) - 1
            if at >= 0:  # A command's reply is dropped on arrival, never paired.
                answers[order[at]] = sequence
        return answers
