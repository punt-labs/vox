"""``PlayOrder`` -- which part of a program follows, and which one was before."""

from __future__ import annotations

import random
from bisect import bisect_left, bisect_right
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from punt_vox.core.types.programs.playback_settings import PlaybackSettings
    from punt_vox.daemon.programs.part import Part

__all__ = ["PlayOrder"]


@final
class PlayOrder:
    """Choose parts by the user's shuffle and repeat, as they are at each move.

    A round is one pass through the program. The parts heard in this one are what
    shuffle leaves out of its choice, and the way back. The round before is kept
    too, so that the way back does not end where repeat began again.

    Every method takes the parts that can be played now. They change while a program
    plays: a part is finished, or an album is deleted. In order, a part that has left
    the program still has its place in it, so what follows is what followed it before.
    """

    __slots__ = ("_before", "_choose", "_place", "_round", "_settings")
    _settings: Callable[[], PlaybackSettings]
    _place: Callable[[Part], tuple[int, int]]
    _choose: Callable[[Sequence[Part]], Part]
    _round: list[Part]  # each once, the playing part last
    _before: list[Part]

    def __new__(
        cls,
        settings: Callable[[], PlaybackSettings],
        place: Callable[[Part], tuple[int, int]],
        choose: Callable[[Sequence[Part]], Part] = random.choice,
    ) -> Self:
        """Create an order that has not started.

        ``place`` gives a part's place in the program, also once it has left it.
        """
        self = super().__new__(cls)
        self._settings = settings
        self._place = place
        self._choose = choose
        self._round = []
        self._before = []
        return self

    def start(self, part: Part) -> None:
        """Begin the program at *part*."""
        self._round = [part]
        self._before = []

    def has_next(self, pool: tuple[Part, ...]) -> bool:
        """Return whether :meth:`advance` would find a part."""
        return bool(pool) and (self._settings().repeat or bool(self._ahead(pool)))

    # None is the documented "the program is over" contract.
    def advance(self, pool: tuple[Part, ...]) -> Part | None:
        """Move to the part that follows, or return ``None`` when none does."""
        if not self.has_next(pool):
            return None
        ahead = self._ahead(pool) or self._begin_round(pool)
        part = self._choose(ahead) if self._settings().shuffle else ahead[0]
        self._enter(part)
        return part

    # None is the documented "nothing can be played" contract.
    def go_back(self, pool: tuple[Part, ...]) -> Part | None:
        """Move to the part before, or to the playing one when there is none."""
        if not pool:
            return None
        left = self._round.pop()
        if self._settings().shuffle:
            before = self._heard_before(pool)
        else:
            before = next(reversed(self._around(left, pool)[0]), None)
        part = before or (left if left in pool else pool[0])
        self._enter(part)
        return part

    def _ahead(self, pool: tuple[Part, ...]) -> tuple[Part, ...]:
        """Return the parts of this round still to come, in the program's order."""
        if self._settings().shuffle:
            return tuple(part for part in pool if part not in self._round)
        return self._around(self._round[-1], pool)[1]

    def _around(
        self, part: Part, pool: tuple[Part, ...]
    ) -> tuple[tuple[Part, ...], tuple[Part, ...]]:
        """Return the parts that come before *part* in the program, and after it."""
        if part in pool:
            index = pool.index(part)
            return pool[:index], pool[index + 1 :]
        place = self._place(part)
        before = bisect_left(pool, place, key=self._place)
        after = bisect_right(pool, place, key=self._place)
        return pool[:before], pool[after:]

    def _begin_round(self, pool: tuple[Part, ...]) -> tuple[Part, ...]:
        """Start again, and return the parts that may come first.

        Shuffle leaves out the one just heard, unless it is the only one.
        """
        self._before, self._round = self._round, []
        if not self._settings().shuffle:
            return pool
        return tuple(part for part in pool if part != self._before[-1]) or pool

    # None is the documented "nothing was heard before" contract.
    def _heard_before(self, pool: tuple[Part, ...]) -> Part | None:
        """Return the last part heard that can still be played."""
        while self._round or self._before:
            if not self._round:
                self._round, self._before = self._before, []
            if self._round[-1] in pool:
                return self._round[-1]
            self._round.pop()
        return None

    def _enter(self, part: Part) -> None:
        """Make *part* the playing one, with one place in the round."""
        if part in self._round:
            self._round.remove(part)
        self._round.append(part)
