"""The playing source -- a cursor that walks a live Selection of finished parts.

``SelectionPlayback`` is the one playing :class:`PlaybackSource`. It plays the
parts of a :class:`Selection`, each found by its :class:`PlayOrder`. It plays only
finished parts and generates nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.programs.play_order import PlayOrder
from punt_vox.daemon.programs.playback_source import Cue
from punt_vox.daemon.programs.status_sources import Place

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.selection import Selection

__all__ = ["SelectionPlayback"]

_NOTHING_LEFT: Final = "no finished tracks are left to play"


@final
class SelectionPlayback:
    """A cursor over a Selection that plays it through.

    The pool is read from the selection at every pick, never cached: a track
    a creation finishes while this plays takes its place in the order. The
    cursor is the cue of the playing part, and its position is found in the pool
    as it is now, so a track that lands earlier in index order shifts the
    position rather than the part. Every move, and every restart, makes a new cue.
    """

    __slots__ = ("_cue", "_order", "_selection")
    _selection: Selection
    _order: PlayOrder
    _cue: Cue | None  # None means nothing plays -- the documented contract

    # ``start`` is None to begin at the first finished part.
    def __new__(
        cls,
        selection: Selection,
        start: Part | None = None,
        settings: Callable[[], PlaybackSettings] = PlaybackSettings,
    ) -> Self:
        """Create a playback at ``start``, a part of the selection.

        ``settings`` returns the user's choices as they are when it is called.
        """
        self = super().__new__(cls)
        self._selection = selection
        self._order = PlayOrder(settings, selection.place_of)
        self._cue = None
        first = start or next(iter(selection.playable_pool()), None)
        if first is not None:
            self._order.start(first)
            self._cue = Cue(first)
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
        return self.place().number

    @property
    def has_next(self) -> bool:
        """Return whether a next would move the cursor."""
        return self.place().has_next

    def place(self) -> Place:
        """Return where the playing track is, from one read of the pool.

        A status call asks for all of it; reading the shelves once keeps manifest
        reads on the daemon's event loop to one per album per call.
        """
        pool = self._selection.playable_pool()
        part = self.playing
        if part is None:
            return Place(None, len(pool), has_next=False)
        number = pool.index(part) + 1 if part in pool else None
        return Place(number, len(pool), has_next=self._order.has_next(pool))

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

    def rotate(self) -> bool:
        """Move to the part that follows; ``False`` once the program is over.

        A pool that is empty now -- its albums deleted underneath -- is not a
        program played to its end: the cursor stops, and :attr:`stopped_reason`
        tells the user why. A manifest that cannot be read is not an empty pool:
        its shelf serves the parts it last read.
        """
        pool = self._selection.playable_pool()
        if not pool:
            self._cue = None
            return True
        return self._start(self._order.advance(pool))

    def step_forward(self) -> bool:
        """Move the cursor to the part an end would move it to, if there is one.

        A step that finds none is a modelled no-op: ``False`` is returned, so the
        single writer fires no interrupt and the current part plays on.
        """
        if self._cue is None:
            return False
        return self._start(self._order.advance(self._selection.playable_pool()))

    def step_back(self) -> bool:
        """Move the cursor to the part before, or start the playing one again.

        Return ``False``, a no-op, only when nothing plays or the pool is empty.
        """
        if self._cue is None:
            return False
        return self._start(self._order.go_back(self._selection.playable_pool()))

    # The part is None when the order found none, which is a move that did not happen.
    def _start(self, part: Part | None) -> bool:
        """Cue *part*; return whether there was one."""
        if part is None:
            return False
        self._cue = Cue(part)
        return True

    @property
    def is_off(self) -> bool:
        """Return whether nothing plays: a cursor that ran out of parts is off.

        Once its albums are gone the cursor holds no part, so it refuses pause
        and resume, as a stopped one does.
        """
        return self._cue is None
