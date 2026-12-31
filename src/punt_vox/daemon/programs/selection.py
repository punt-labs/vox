"""The ordered ``Selection`` of ready Parts and the album-tagged ``SelectedPart``.

A ``Selection`` is what playback plays: the ready Parts of one or more
albums, read in order at every pick. Each :class:`SelectedPart` carries an
*opaque locator* -- the album's directory-name string, never a live ``Path``,
so this module imports no ``pathlib``; the store dereferences the locator to a
directory. A union of two albums whose files both count ``001.mp3`` stays
distinct because each part's :attr:`SelectedPart.playable` identity is
namespaced by its album, so no two members of a selection are the same Part.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.selection_shelf import AlbumShelf, FixedShelf

if TYPE_CHECKING:
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.selection_shelf import Shelf

__all__ = ["SelectedPart", "Selection", "TrackChoice", "TrackFile", "TrackNumber"]


@final
@dataclass(frozen=True, slots=True)
class SelectedPart:
    """One ready Part drawn from an album, tagged with its opaque locator.

    ``locator`` is the album's directory-name string (the persistence seam
    resolves it to a ``Path``), and ``album`` is its id. :attr:`playable` is a
    selection-unique Part whose identity is namespaced ``<album>/<file>`` so two
    albums that both hold ``001.mp3`` contribute distinct members to a union,
    and a playing part stays the same one when a sync renames its folder.
    """

    part: Part
    locator: str
    album: str

    @property
    def playable(self) -> Part:
        """Return a selection-unique Part (``<album>/<file>``) for playback."""
        return Part(f"{self.album}/{self.part.identity}", self.part.index)

    @staticmethod
    def album_of(playable: Part) -> str:
        """Return the id of the album a :attr:`playable` Part was drawn from."""
        return playable.identity.partition("/")[0]


@final
@dataclass(frozen=True, slots=True)
class TrackNumber:
    """A track by its place among the finished tracks, the first being 1."""

    number: int

    def pick(self, parts: tuple[SelectedPart, ...]) -> SelectedPart:
        """Return the track that has this place in ``parts``.

        Raises:
            ValueError: If there is no such place.
        """
        if not 1 <= self.number <= len(parts):
            tracks = "is 1 finished track"
            if len(parts) != 1:
                tracks = f"are {len(parts)} finished tracks"
            msg = f"cannot play {self}: there {tracks}"
            raise ValueError(msg)
        return parts[self.number - 1]

    def __str__(self) -> str:
        return f"track {self.number}"


@final
@dataclass(frozen=True, slots=True)
class TrackFile:
    """A track by its file, which stays the same when its place changes."""

    file: str

    def pick(self, parts: tuple[SelectedPart, ...]) -> SelectedPart:
        """Return the track of ``parts`` with this file.

        Raises:
            ValueError: If none of them has it.
        """
        for selected in parts:
            if selected.part.identity == self.file:
                return selected
        msg = f"cannot play {self}: it is no longer in the album"
        raise ValueError(msg)

    def __str__(self) -> str:
        return "the chosen track"


type TrackChoice = TrackNumber | TrackFile


@final
class Selection:
    """The finished parts of one or more albums, read when playback asks.

    A selection holds the albums, not a copy of their parts: every read goes
    to the shelves, so a track a creation finishes while the selection plays
    is in the next pick. Equality is over the shelves -- two selections over
    the same albums are the same selection whatever the albums hold now.
    """

    __slots__ = ("_shelves",)
    _shelves: tuple[Shelf, ...]

    def __new__(cls, shelves: tuple[Shelf, ...]) -> Self:
        """Create a selection over ``shelves``, in order."""
        self = super().__new__(cls)
        self._shelves = shelves
        return self

    @classmethod
    def live(cls, albums: Iterable[Album]) -> Self:
        """Build a Selection that reads each catalog album's parts at every pick."""
        return cls(tuple(AlbumShelf(album) for album in albums))

    @classmethod
    def from_albums(cls, albums: Iterable[tuple[str, Sequence[Part]]]) -> Self:
        """Build a Selection over fixed ``(locator, ready_parts)`` pairs, in order."""
        return cls(
            tuple(FixedShelf(locator, tuple(ready)) for locator, ready in albums)
        )

    @property
    def parts(self) -> tuple[SelectedPart, ...]:
        """Return the selected parts in order, as the shelves hold them now."""
        return tuple(
            SelectedPart(part, shelf.locator, shelf.album)
            for shelf in self._shelves
            for part in shelf.ready_parts()
        )

    def playable_pool(self) -> tuple[Part, ...]:
        """Return the selection-unique playable Parts , in order, as they are now."""
        return tuple(
            SelectedPart(part, shelf.locator, shelf.album).playable
            for shelf in self._shelves
            for part in shelf.ready_parts()
        )

    def place_of(self, playable: Part) -> tuple[int, int]:
        """Return the place of the album of *playable* here, and its number in that.

        A part drawn from this selection keeps its place when it leaves its album.
        """
        albums = [shelf.album for shelf in self._shelves]
        return albums.index(SelectedPart.album_of(playable)), playable.index

    # None is the documented "every album read cleanly" contract.
    def read_fault(self) -> str | None:
        """Return the first album read fault of the latest picks, or ``None``."""
        return next(
            (shelf.fault for shelf in self._shelves if shelf.fault is not None), None
        )

    def __len__(self) -> int:
        return sum(len(shelf.ready_parts()) for shelf in self._shelves)

    def __bool__(self) -> bool:
        return any(shelf.ready_parts() for shelf in self._shelves)

    def __iter__(self) -> Iterator[SelectedPart]:
        for shelf in self._shelves:
            for part in shelf.ready_parts():
                yield SelectedPart(part, shelf.locator, shelf.album)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Selection):
            return NotImplemented
        return self._shelves == other._shelves

    def __hash__(self) -> int:
        return hash((Selection, self._shelves))

    def __repr__(self) -> str:
        return f"Selection(shelves={len(self._shelves)})"
