"""One album's creation bookkeeping: the tracks held and the tracks unrecorded."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Iterable

    from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrack

__all__ = ["AlbumLedger"]


@final
class AlbumLedger:
    """The track indices running creations hold for one album, and the lost ones.

    A held index is being made now; an unrecorded one was finished or failed
    but its manifest write failed. Neither is made again by a later creation:
    the first is underway, and the second already spent its credits.
    """

    __slots__ = ("_held", "_unmade", "_unrecorded")
    _held: set[int]
    _unmade: dict[int, str]  # index -> why an outage left the track unmade
    _unrecorded: dict[int, UnrecordedTrack]

    def __new__(cls) -> Self:
        """Create an empty ledger."""
        self = super().__new__(cls)
        self._held = set()
        self._unmade = {}
        self._unrecorded = {}
        return self

    @property
    def is_busy(self) -> bool:
        """Return whether a creation holds any track of this album."""
        return bool(self._held)

    @property
    def is_empty(self) -> bool:
        """Return whether the ledger holds nothing worth keeping."""
        return not any((self._held, self._unrecorded, self._unmade))

    def taken(self) -> frozenset[int]:
        """Return the indices a new creation must leave alone."""
        return frozenset(self._held | self._unrecorded.keys())

    def held_count(self) -> int:
        """Return how many tracks running creations hold."""
        return len(self._held)

    def hold(self, indices: Iterable[int]) -> None:
        """Hold ``indices`` for a creation that is about to make them."""
        held = tuple(indices)
        for index in held:
            self._unmade.pop(index, None)
        self._held.update(held)

    def leave_unmade(self, index: int, reason: str) -> None:
        """Remember that an outage left ``index`` unmade, for ``reason``.

        Not a hold: a later creation makes the track again.
        """
        self._unmade[index] = reason

    def abandon(self, indices: Iterable[int], reason: str) -> None:
        """Release the held ``indices`` and leave them unmade, for ``reason``.

        Only an index still held is touched: one that ended is recorded or lost.
        """
        still_held = self._held.intersection(indices)
        self._held -= still_held
        self._unmade.update(dict.fromkeys(still_held, reason))

    def unmade(self) -> dict[int, str]:
        """Return the tracks an outage left unmade, with the last reason each."""
        return dict(self._unmade)

    def release(self, index: int) -> None:
        """Release ``index``: its track ended, however it ended."""
        self._held.discard(index)

    def lose(self, track: UnrecordedTrack) -> None:
        """Remember ``track``, whose outcome could not be written."""
        self._unrecorded[track.index] = track

    def recovered(self, index: int) -> None:
        """Forget the lost track ``index``: its outcome is in the manifest now."""
        self._unrecorded.pop(index, None)

    def unrecorded(self) -> tuple[UnrecordedTrack, ...]:
        """Return the tracks whose outcome could not be written, by index."""
        return tuple(self._unrecorded[i] for i in sorted(self._unrecorded))
