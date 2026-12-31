"""One album's creation bookkeeping: the tracks held and the tracks unrecorded."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Iterable

    from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrack
    from punt_vox.daemon.programs.producer import PartSpec

__all__ = ["AlbumLedger"]


@final
@dataclass(frozen=True, slots=True)
class _Unmade:
    """A track an outage left unmade."""

    prompt: str
    reason: str


@final
class AlbumLedger:
    """The track indices running creations hold for one album, and the lost ones.

    A held index is being made now; an unrecorded one was finished or failed
    but its manifest write failed. Neither is made again by a later creation:
    the first is underway, and the second already spent its credits.
    """

    __slots__ = ("_held", "_unmade", "_unrecorded")
    _held: dict[int, PartSpec]
    _unmade: dict[int, _Unmade]
    _unrecorded: dict[int, UnrecordedTrack]

    def __new__(cls) -> Self:
        """Create an empty ledger."""
        self = super().__new__(cls)
        self._held = {}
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
        return frozenset(self._held.keys() | self._unrecorded.keys())

    def tracks(self) -> tuple[tuple[int, str], ...]:
        """Return the index and prompt of each taken track: made, or being made."""
        held = ((index, spec.prompt) for index, spec in self._held.items())
        lost = ((i, track.entry.prompt or "") for i, track in self._unrecorded.items())
        return (*held, *lost)

    def unmade_indices(self) -> dict[str, int]:
        """Return the index of each track an outage left unmade, by its prompt."""
        return {track.prompt: index for index, track in self._unmade.items()}

    def held_count(self) -> int:
        """Return how many tracks running creations hold."""
        return len(self._held)

    def held(self) -> dict[int, str]:
        """Return the held indices, each with the name its track is given."""
        return {index: spec.tags.title for index, spec in self._held.items()}

    def hold(self, specs: Iterable[PartSpec]) -> None:
        """Hold the tracks ``specs`` describe for a creation about to make them.

        One an outage left unmade is made now, though it may have another index.
        """
        new = {spec.index: spec for spec in specs}
        prompts = {spec.prompt for spec in new.values()}
        self._unmade = {
            index: track
            for index, track in self._unmade.items()
            if index not in new and track.prompt not in prompts
        }
        self._held.update(new)

    def leave_unmade(self, index: int, reason: str) -> None:
        """Remember that an outage left the held ``index`` unmade, for ``reason``.

        Not a hold: a later creation makes the track again.
        """
        self._unmade[index] = _Unmade(self._held[index].prompt, reason)

    def abandon(self, indices: Iterable[int], reason: str) -> None:
        """Release the held ``indices`` and leave them unmade, for ``reason``.

        Only an index still held is touched: one that ended is recorded or lost.
        """
        for index in self._held.keys() & set(indices):
            self.leave_unmade(index, reason)
            del self._held[index]

    def forget_unmade(self, made: set[str]) -> bool:
        """Forget the unmade tracks whose prompt is in ``made``; say if any was."""
        there = [i for i, track in self._unmade.items() if track.prompt in made]
        for index in there:
            del self._unmade[index]
        return bool(there)

    def unmade(self) -> dict[int, str]:
        """Return the tracks an outage left unmade, with the last reason each."""
        return {index: track.reason for index, track in self._unmade.items()}

    def release(self, index: int) -> None:
        """Release ``index``: its track ended, however it ended."""
        self._held.pop(index, None)

    def lose(self, track: UnrecordedTrack) -> None:
        """Remember ``track``, whose outcome could not be written."""
        self._unrecorded[track.index] = track

    def recovered(self, index: int) -> None:
        """Forget the lost track ``index``: its outcome is in the manifest now."""
        self._unrecorded.pop(index, None)

    def unrecorded(self) -> tuple[UnrecordedTrack, ...]:
        """Return the tracks whose outcome could not be written, by index."""
        return tuple(self._unrecorded[i] for i in sorted(self._unrecorded))
