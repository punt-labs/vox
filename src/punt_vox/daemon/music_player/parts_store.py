"""What was last read of each album's parts, and what became of the read."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part_entry import PartEntry

__all__ = ["PartsState", "PartsStore"]

logger = logging.getLogger(__name__)


class PartsState(StrEnum):
    """What became of the last read of an album's parts."""

    UNREAD = "unread"
    READ = "read"
    UNREADABLE = "unreadable"
    DELETED = "deleted"


@final
@dataclass(frozen=True, slots=True)
class _Reading:
    """The finished parts last read, and how the latest read ended."""

    parts: tuple[PartEntry, ...]
    state: PartsState


_NEVER: Final = _Reading((), PartsState.UNREAD)


@final
class PartsStore:
    """Finished parts per album, replaced wholesale by each read.

    A read replaces the mapping in one assignment, so a reader on another thread
    sees it before or after, never half done.
    """

    __slots__ = ("_readings",)
    _readings: dict[AlbumId, _Reading]

    def __new__(cls) -> Self:
        """Create an empty store."""
        self = super().__new__(cls)
        self._readings = {}
        return self

    def get(self, album_id: AlbumId) -> tuple[PartEntry, ...]:
        """Return the album's last-read parts, in order; none if never read."""
        return self._readings.get(album_id, _NEVER).parts

    def state(self, album_id: AlbumId) -> PartsState:
        """Return how the latest read of the album ended."""
        return self._readings.get(album_id, _NEVER).state

    def read(self, albums: tuple[Album, ...]) -> None:
        """Read each album's manifest from disk and hold its finished parts.

        Blocking, one disk read per album. An album deleted from disk, or one that
        cannot be read now, keeps the parts last read, because its current part
        sounds on; only its state changes. ``LookupError`` is the catalog's
        documented "this was deleted" contract. Every other fault propagates, once it
        is recorded, for the caller to report and to try again.
        """
        fresh: dict[AlbumId, _Reading] = {}
        for album in albums:
            held = self._readings.get(album.id, _NEVER)
            try:
                parts = album.read().parts
            except LookupError:
                if held.state is not PartsState.DELETED:
                    logger.warning("album %s is no longer on disk", album.id)
                fresh[album.id] = replace(held, state=PartsState.DELETED)
            except (OSError, ValueError):
                failed = replace(held, state=PartsState.UNREADABLE)
                self._readings = {**self._readings, album.id: failed}
                raise
            else:
                ready = tuple(part for part in parts if part.is_ready)
                fresh[album.id] = _Reading(ready, PartsState.READ)
        self._readings = fresh
