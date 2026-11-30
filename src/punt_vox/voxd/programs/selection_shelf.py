"""The albums a ``Selection`` draws from, read at the moment playback picks."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.voxd.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from punt_vox.voxd.programs.catalog import Album
    from punt_vox.voxd.programs.part import Part

__all__ = ["AlbumShelf", "FixedShelf", "Shelf"]

logger = logging.getLogger(__name__)


class Shelf(Protocol):
    """One album's finished parts, as playback sees them when it asks."""

    @property
    def locator(self) -> str:
        """Return the album's opaque directory locator."""
        ...

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the album's finished parts, ordered by index."""
        ...


@final
class AlbumShelf:
    """A catalog album read live, so a track finished mid-play is there next pick.

    Playback never hears that a track was made: it reads the manifest each
    time it chooses, and a creation writing into the album is invisible to it
    except through what the manifest holds. An album deleted underneath, or
    one whose manifest cannot be read, is an empty contributor, logged, never a
    crash in the playback loop.
    """

    __slots__ = ("_album",)
    _album: Album

    def __new__(cls, album: Album) -> Self:
        """Create a live shelf over ``album``."""
        self = super().__new__(cls)
        self._album = album
        return self

    @property
    def locator(self) -> str:
        """Return the album's opaque directory locator."""
        return self._album.locator

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the album's finished parts as the manifest holds them now."""
        try:
            return self._album.ready_parts()
        except AlbumNotFoundError as exc:
            logger.warning("skipping missing album %s: %s", self._album.id.value, exc)
        except (OSError, ValueError) as exc:
            # Unreadable or torn, unlike a deleted album: a fault worth an ERROR.
            logger.error("skipping unreadable album %s: %s", self._album.id.value, exc)
        return ()

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, AlbumShelf):
            return NotImplemented
        return self._album == other._album

    def __hash__(self) -> int:
        return hash((AlbumShelf, self._album))

    def __repr__(self) -> str:
        return f"AlbumShelf({self._album!r})"


@final
@dataclass(frozen=True, slots=True)
class FixedShelf:
    """A shelf whose parts never change -- a known set, as tests and tools give."""

    locator: str
    parts: tuple[Part, ...]

    def ready_parts(self) -> tuple[Part, ...]:
        """Return the fixed parts."""
        return self.parts
