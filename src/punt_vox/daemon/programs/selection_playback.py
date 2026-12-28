"""The playing source -- a rotation cursor over a live Selection of finished parts.

``SelectionPlayback`` is the one playing :class:`PlaybackSource`: a
shuffle-rotation over a :class:`Selection` that may span albums. Anti-repeat is
delegated to the injected :class:`PlaybackPolicy`, so "no immediate repeat" is
defined once. It plays only finished parts and generates nothing.
"""

from __future__ import annotations

from typing import Final, Self, final

from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.playback_policy import Advance, PlaybackPolicy
from punt_vox.daemon.programs.playback_source import Cue
from punt_vox.daemon.programs.selection import Selection

__all__ = ["SelectionPlayback"]

_NOTHING_LEFT: Final = "no finished tracks are left to play"


@final
class SelectionPlayback:
    """A cursor over a Selection: begins at the first track, rotates on advance.

    The pool is read from the selection at every pick, never cached: a track
    a creation finishes while this plays is there at the next advance. The
    cursor is the cue of the playing part, and its position is found in the pool
    as it is now, so a track that lands earlier in index order shifts the
    position rather than the part. Every move, and every restart, makes a new cue.
    """

    __slots__ = ("_cue", "_policy", "_selection")
    _selection: Selection
    _policy: PlaybackPolicy
    _cue: Cue | None  # None means nothing plays -- the documented contract

    def __new__(cls, selection: Selection, policy: PlaybackPolicy) -> Self:
        """Create a selection playback at the selection's first finished part."""
        self = super().__new__(cls)
        self._selection = selection
        self._policy = policy
        pool = selection.playable_pool()
        self._cue = Cue(pool[0]) if pool else None
        return self

    @property
    def selection(self) -> Selection:
        """Return the Selection this cursor plays."""
        return self._selection

    @property
    def playing(self) -> Part | None:
        """Return the (selection-unique) Part currently playing, or ``None``."""
        return None if self._cue is None else self._cue.part

    # None is the documented "nothing plays" contract.
    @property
    def cue(self) -> Cue | None:
        """Return the current start of the playing part, or ``None``."""
        return self._cue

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
        return None if index is None else (index + 1, len(pool))

    # None is the documented "no current fault" contract.
    @property
    def read_fault(self) -> str | None:
        """Return an album read fault while a part plays, else ``None``.

        Once the cursor has stopped nothing reads the albums for playback, so
        an older fault would describe a read no one is making.
        """
        return None if self._cue is None else self._selection.read_fault()

    # None is the documented "still playing" contract: there is no reason.
    @property
    def stopped_reason(self) -> str | None:
        """Return why nothing plays, or ``None`` while a part is playing."""
        return None if self._cue is not None else _NOTHING_LEFT

    def rotate(self) -> None:
        """Advance to another finished part (the end-of-part advance).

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
            self._cue = None
            return
        result = self._policy.next_part(pool, self.playing)
        if not isinstance(result, Advance):
            msg = "selection policy signalled COMPLETE, which a radio has no end for"
            raise AssertionError(msg)
        self._cue = Cue(result.part)

    def step_forward(self) -> bool:
        """Move the cursor to the next part, stalling at the last.

        A playing part that has left the pool has no next one, so the first part
        starts. A stall and an empty pool are the modelled no-ops: ``False`` is
        returned, so the single writer fires no interrupt and the current part
        plays on.
        """
        pool = self._selection.playable_pool()
        index = self._index(pool)
        return self._start(pool, 0 if index is None else index + 1)

    def step_back(self) -> bool:
        """Move the cursor to the previous part, or start the first one again.

        A playing part that has left the pool has no previous one, so the first
        part starts. Return ``False``, a no-op, only when nothing plays or the
        pool is empty.
        """
        pool = self._selection.playable_pool()
        return self._start(pool, max((self._index(pool) or 0) - 1, 0))

    def _start(self, pool: tuple[Part, ...], index: int) -> bool:
        """Cue the part at *index*; ``False`` past the end or when nothing plays."""
        if self._cue is None or index >= len(pool):
            return False
        self._cue = Cue(pool[index])
        return True

    # None is the documented "not in the pool" contract: nothing plays.
    def _index(self, pool: tuple[Part, ...]) -> int | None:
        """Return the playing part's 0-based place in ``pool``, or ``None``."""
        if self._cue is None or self._cue.part not in pool:
            return None
        return pool.index(self._cue.part)

    @property
    def is_off(self) -> bool:
        """Return whether nothing plays: a cursor emptied by rotation is off.

        Once its albums are gone the cursor holds no part, so it protects no
        album from removal and refuses pause and resume, as a stopped one does.
        """
        return self._cue is None
