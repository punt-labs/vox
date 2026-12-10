"""The playing source -- a rotation cursor over a live Selection of finished parts.

``SelectionPlayback`` is the one playing :class:`PlaybackSource`: a
shuffle-rotation over a :class:`Selection` that may span albums. Anti-repeat is
delegated to the injected :class:`PlaybackPolicy`, so "no immediate repeat" is
defined once. It plays only finished parts and generates nothing.
"""

from __future__ import annotations

from typing import Final, Self, final

from punt_vox.voxd.programs.part import Part
from punt_vox.voxd.programs.playback_policy import Advance, PlaybackPolicy
from punt_vox.voxd.programs.selection import Selection

__all__ = ["SelectionPlayback"]

_NOTHING_LEFT: Final = "no finished tracks are left to play"


@final
class SelectionPlayback:
    """A cursor over a Selection: begins at the first track, rotates on advance.

    The pool is read from the selection at every pick, never cached: a track
    a creation finishes while this plays is there at the next advance. The
    cursor is the playing part itself, and its position is found in the pool
    as it is now, so a track that lands earlier in index order shifts the
    position rather than the part.
    """

    __slots__ = ("_last_played", "_playing", "_policy", "_selection")
    _selection: Selection
    _policy: PlaybackPolicy
    _playing: Part | None
    _last_played: Part | None

    def __new__(cls, selection: Selection, policy: PlaybackPolicy) -> Self:
        """Create a selection playback at the selection's first finished part."""
        self = super().__new__(cls)
        self._selection = selection
        self._policy = policy
        pool = selection.playable_pool()
        self._playing = pool[0] if pool else None
        self._last_played = None
        return self

    @property
    def selection(self) -> Selection:
        """Return the Selection this cursor plays."""
        return self._selection

    @property
    def playing(self) -> Part | None:
        """Return the (selection-unique) Part currently playing, or ``None``."""
        return self._playing

    @property
    def position(self) -> int | None:
        """Return the playing track's 1-based position in the pool, or ``None``."""
        index = self._index(self._selection.playable_pool())
        return None if index is None else index + 1

    # None is the documented "nothing plays" contract.
    def place(self) -> tuple[int, int] | None:
        """Return ``(position, size)`` of the playing track from one read of the pool.

        A status call asks for both; reading the shelves once keeps manifest
        reads on the daemon's event loop to one per album per call.
        """
        pool = self._selection.playable_pool()
        index = self._index(pool)
        if index is None:
            # A loaded track missing from a live pool (its manifest edited or
            # removed) is still playing until mpv reports its end: keep the
            # place it last had rather than reporting nothing plays.
            return self._last_place if self._playing is not None else None
        self._last_place = (index + 1, len(pool))
        return self._last_place

    # None is the documented "no current fault" contract.
    @property
    def read_fault(self) -> str | None:
        """Return an album read fault while a part plays, else ``None``.

        Once the cursor has stopped nothing reads the albums for playback, so
        an older fault would describe a read no one is making.
        """
        return None if self._playing is None else self._selection.read_fault()

    # None is the documented "still playing" contract: there is no reason.
    @property
    def stopped_reason(self) -> str | None:
        """Return why nothing plays, or ``None`` while a part is playing."""
        return None if self._playing is not None else _NOTHING_LEFT

    @property
    def last_played(self) -> Part | None:
        """Return the Part played immediately before, or ``None``."""
        return self._last_played

    def rotate(self) -> None:
        """Advance to another finished part (auto-advance, next, skip).

        The policy's anti-repeat rule picks from the pool as it is now; a
        singleton pool replays its sole member. A pool that is empty now --
        its albums deleted underneath -- stops the cursor, so the loop idles
        instead of replaying a part whose file is gone. A manifest that cannot
        be read is not an empty pool: its shelf serves the parts it last read.

        Raises:
            AssertionError: If the rotation policy returns an invalid result.
        """
        pool = self._selection.playable_pool()
        if not pool:
            self._last_played, self._playing = self._playing, None
            return
        result = self._policy.next_part(pool, self._playing)
        if not isinstance(result, Advance):
            msg = "selection policy signalled COMPLETE, which a radio has no end for"
            raise AssertionError(msg)
        self._last_played = self._playing
        self._playing = result.part

    def step_forward(self) -> bool:
        """Move the cursor to the next part, stalling at the last."""
        return self._step(+1)

    def step_back(self) -> bool:
        """Move the cursor to the previous part, stalling at the first."""
        return self._step(-1)

    def _step(self, delta: int) -> bool:
        """Move the cursor by ``delta`` within the pool; return whether it moved.

        A boundary step and an empty pool are the modelled no-ops: the cursor
        holds and ``False`` is returned, so the single writer fires no interrupt
        and the current part plays on.
        """
        pool = self._selection.playable_pool()
        index = self._index(pool)
        if index is None or not 0 <= index + delta < len(pool):
            return False
        self._last_played = self._playing
        self._playing = pool[index + delta]
        return True

    # None is the documented "not in the pool" contract: nothing plays.
    def _index(self, pool: tuple[Part, ...]) -> int | None:
        """Return the playing part's 0-based place in ``pool``, or ``None``."""
        if self._playing is None or self._playing not in pool:
            return None
        return pool.index(self._playing)

    @property
    def is_off(self) -> bool:
        """Return ``False``: a selection is a program being played."""
        return False

    @property
    def advances_on_end(self) -> bool:
        """Whether the loop should auto-advance this radio on a track end."""
        return self._playing is not None
