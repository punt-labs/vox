"""A session's exchanges, ordered by sender sequence and bounded by memory."""

from __future__ import annotations

import logging
import math
from bisect import bisect_left
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Self, final

__all__ = [
    "AVERAGE_EXCHANGE_CHARS",
    "EXCHANGE_CHARS",
    "KEPT_EXCHANGES",
    "MESSAGE_CHARS",
    "Exchange",
    "HookExchanges",
]

# The bounds below are memory bounds, not a choice about what a call may know.
# One real session had over 100 prompts totalling about 460,000 characters, so
# a prompt averages 4,600 characters; a reply is assumed to be the same size (it
# was not measured), which makes an exchange about 9,200 characters. The store
# keeps five times the largest session seen, so a long session is held whole.
# The budget counts characters, and CPython stores one byte per character up to
# U+00FF, two up to U+FFFF and four above. At 64 retained sessions the worst case
# is therefore 294 MB of Latin-1 text, 589 MB of text with any character above
# U+00FF in each string, and 1.2 GB of emoji; it is a few MB for the one or two
# sessions a person actually has open.
AVERAGE_EXCHANGE_CHARS: Final = 2 * 4_600
KEPT_EXCHANGES: Final = 500
EXCHANGE_CHARS: Final = KEPT_EXCHANGES * AVERAGE_EXCHANGE_CHARS
# One message larger than four average exchanges is a runaway (a pasted log), and
# is clipped; every other message is kept whole.
MESSAGE_CHARS: Final = 4 * AVERAGE_EXCHANGE_CHARS
_REPLIES_PER_PROMPT: Final = 4  # A turn can Stop more than once; keep the newest.
_MAX_COMMANDS: Final = 4 * KEPT_EXCHANGES  # Only their sequences are kept.


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Exchange:
    """One user prompt and the assistant reply that followed it."""

    prompt: str
    reply: str  # Empty while the session has not answered yet.
    # The prompt's sender sequence: a stable position that survives older
    # exchanges aging out. It is not part of what makes two exchanges equal.
    sequence: int = field(default=0, compare=False)
    # A message cut at the store (a runaway) must not look whole to the agent.
    # Like the sequence, the flags are not part of what makes two exchanges equal.
    prompt_clipped: bool = field(default=False, compare=False)
    reply_clipped: bool = field(default=False, compare=False)


@final
class HookExchanges:
    """Keep one session's exchanges whole, oldest ones aging out past a budget.

    A prompt and a reply arrive as separate hook events, possibly out of order,
    so each is stored under its sender sequence and paired when read: a reply
    belongs to the newest prompt or command before it.
    """

    __slots__ = ("_budget", "_clipped", "_commands", "_dropped", "_prompts", "_replies")
    _budget: int
    _clipped: set[tuple[str, int]]  # ("prompt" or "reply", sequence) of a cut message.
    _commands: dict[int, None]
    _dropped: int  # Prompts aged out past the budget since the session began.
    _prompts: dict[int, str]
    _replies: dict[int, str]

    def __new__(cls, budget: int = EXCHANGE_CHARS) -> Self:
        """Hold at most ``budget`` characters of prompts and replies.

        Raises:
            ValueError: When ``budget`` is negative.
        """
        if budget < 0:
            raise ValueError(f"exchange budget must not be negative, not {budget}")
        self = super().__new__(cls)
        self._budget = budget
        self._clipped = set()
        self._commands = {}
        self._dropped = 0
        self._prompts = {}
        self._replies = {}
        return self

    def prompt(self, sequence: int, text: str, *, clipped: bool = False) -> None:
        """Record a submitted prompt; the first one seen for a sequence stands."""
        if sequence not in self._prompts and clipped:
            self._clipped.add(("prompt", sequence))
        self._prompts.setdefault(sequence, text)
        self._trim()

    def command(self, sequence: int) -> None:
        """Record a slash command: it is no exchange, and nobody reads its reply.

        The command is only a boundary, so a reply that follows it belongs to no
        exchange. Replies already stored after it are dropped here; later ones are
        dropped on arrival, so command replies never crowd out the real ones.
        """
        self._commands[sequence] = None
        self._drop_replies_after(sequence)
        self._trim()

    def _drop_replies_after(self, command: int) -> None:
        """Drop the stored replies between ``command`` and the next turn's start."""
        end = min((s for s in self._starts() if s > command), default=math.inf)
        self._replies = {
            s: t for s, t in self._replies.items() if not command < s < end
        }

    def reply(self, sequence: int, text: str, *, clipped: bool = False) -> None:
        """Record an assistant reply to be paired with the prompt before it."""
        starts = self._starts()
        at = bisect_left(starts, sequence) - 1
        if at >= 0 and starts[at] in self._commands:
            return  # A command's reply: the boundary is all that is kept.
        self._replies[sequence] = text
        self._clipped.discard(("reply", sequence))
        if clipped:
            self._clipped.add(("reply", sequence))
        self._trim()

    def _starts(self) -> list[int]:
        """Return the sequences that begin a turn, prompts and commands, sorted."""
        return sorted(self._prompts.keys() | self._commands)

    @property
    def dropped(self) -> int:
        """Return how many prompts have aged out of the window."""
        return self._dropped

    def recent(self) -> tuple[Exchange, ...]:
        """Return the retained exchanges, oldest first."""
        order = self._starts()
        answers = self._answers(order)
        return tuple(
            Exchange(
                self._prompts[s],
                self._replies.get(answers.get(s, 0), ""),
                s,
                ("prompt", s) in self._clipped,
                ("reply", answers.get(s, 0)) in self._clipped,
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

    def _chars(self) -> int:
        return sum(map(len, self._prompts.values())) + sum(
            map(len, self._replies.values())
        )

    def _trim(self) -> None:
        before = self._dropped
        while self._prompts and self._chars() > self._budget:
            del self._prompts[min(self._prompts)]
            self._dropped += 1
        if self._dropped > before:
            logger.info(
                "Hook exchange: %d oldest prompts aged out past the %d-character "
                "budget (%d aged out in all)",
                self._dropped - before,
                self._budget,
                self._dropped,
            )
        self._forget_before(min(self._prompts, default=0))
        room = _REPLIES_PER_PROMPT * (len(self._prompts) + 1)
        self._replies = self._newest(self._replies, room)
        self._commands = dict.fromkeys(self._newest(self._commands, _MAX_COMMANDS))
        self._forget_flags()

    def _forget_flags(self) -> None:
        """Drop the clipped flags of the messages no longer kept."""
        kept = {"prompt": self._prompts, "reply": self._replies}
        self._clipped = {(k, s) for k, s in self._clipped if s in kept[k]}

    @staticmethod
    def _newest[T](kept: Mapping[int, T], room: int) -> dict[int, T]:
        """Return the ``room`` entries of ``kept`` with the highest sequences."""
        return {s: kept[s] for s in sorted(kept)[-room:]}

    def _forget_before(self, oldest: int) -> None:
        """Drop the replies and commands older than the oldest retained prompt."""
        self._replies = {s: t for s, t in self._replies.items() if s >= oldest}
        self._commands = {s: None for s in self._commands if s > oldest}
