"""The turns before the newest, newest first, screened only as they are read."""

from __future__ import annotations

from typing import Self, final

from punt_vox.voxd.hook_exchanges import Exchange
from punt_vox.voxd.voice_call.session_screen import WITHHELD, SessionScreen

__all__ = ["EarlierTurns"]


@final
class EarlierTurns:
    """Hand out the earlier turns of a session, each screened the first time.

    A long session holds far more turns than a seed can carry, and screening a
    turn costs time in proportion to its length, so a turn the seed never asks
    for is never screened.
    """

    __slots__ = ("_exchanges", "_kinds", "_screened", "_supplier")
    _exchanges: tuple[Exchange, ...]  # Newest first.
    _kinds: list[str]  # The credential kind each screened turn held, or empty.
    _screened: list[Exchange]
    _supplier: Exchange | None  # The exchange whose reply the seed shows apart.

    def __new__(
        cls, newest_first: tuple[Exchange, ...], supplier: Exchange | None
    ) -> Self:
        """Take the earlier exchanges, newest first, and the reply's supplier."""
        self = super().__new__(cls)
        self._exchanges = newest_first
        self._kinds = []
        self._screened = []
        self._supplier = supplier
        return self

    def __len__(self) -> int:
        return len(self._exchanges)

    def newest(self, count: int) -> tuple[Exchange, ...]:
        """Return the ``count`` newest turns, screening those not yet read."""
        while len(self._screened) < min(count, len(self._exchanges)):
            self._screen_next()
        return tuple(self._screened[:count])

    def unread_chars(self, count: int) -> int:
        """Return the characters of the turns after the ``count`` newest, unscreened."""
        return sum(len(e.prompt) + len(e.reply) for e in self._exchanges[count:])

    def withheld_kind(self, count: int) -> str:
        """Return the kind a withheld turn among the ``count`` newest held, or empty."""
        return next((kind for kind in self._kinds[:count] if kind), "")

    def _screen_next(self) -> None:
        exchange = self._exchanges[len(self._screened)]
        screen = SessionScreen()
        reply = exchange.reply if exchange is not self._supplier else ""
        self._screened.append(
            Exchange(
                screen.clean("recent_conversation", exchange.prompt, marker=WITHHELD),
                screen.clean("recent_conversation", reply, marker=WITHHELD),
                exchange.sequence,
            )
        )
        self._kinds.append(screen.withheld.get("recent_conversation", ""))
