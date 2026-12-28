"""What was last read of each album's parts and their audio files."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.paths import covers_dir
from punt_vox.daemon.music_player.album_cover import CoverShelf
from punt_vox.daemon.music_player.track_reader import TrackReader
from punt_vox.daemon.programs.album_details import AlbumDetails

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.store import PartStore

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
    """The finished parts last read, their details, and how the latest read ended."""

    parts: tuple[PartEntry, ...]
    details: AlbumDetails
    state: PartsState


_NEVER: Final = _Reading((), AlbumDetails(), PartsState.UNREAD)


@final
class PartsStore:
    """Finished parts per album and their details, replaced wholesale by each read.

    A read replaces the mapping in one assignment, so a reader on another thread
    sees it before or after, never half done.
    """

    __slots__ = ("_reader", "_readings")
    _readings: dict[AlbumId, _Reading]
    _reader: TrackReader

    def __new__(cls) -> Self:
        """Create an empty store."""
        self = super().__new__(cls)
        self._readings = {}
        self._reader = TrackReader(CoverShelf(covers_dir()))
        return self

    def get(self, album_id: AlbumId) -> tuple[PartEntry, ...]:
        """Return the album's last-read parts, in order; none if never read."""
        return self._readings.get(album_id, _NEVER).parts

    def details(self, album_id: AlbumId) -> AlbumDetails:
        """Return the names, tempos, lengths and covers of :meth:`get`'s parts."""
        return self._readings.get(album_id, _NEVER).details

    def state(self, album_id: AlbumId) -> PartsState:
        """Return how the latest read of the album ended."""
        return self._readings.get(album_id, _NEVER).state

    def read(self, albums: tuple[Album, ...]) -> None:
        """Read each album's manifest and audio files, and hold its finished parts.

        Blocking: the manifest, and each audio file that has changed. An album
        deleted from disk, or one that cannot be read now, keeps the parts last read,
        because its current part sounds on; only its state changes.
        ``LookupError`` is the catalog's documented "this was deleted" contract. Every
        other fault propagates, once it is recorded, for the caller to report and to
        try again.
        """
        fresh: dict[AlbumId, _Reading] = {}
        for album in albums:
            held = self._readings.get(album.id, _NEVER)
            try:
                store = album.open()
            except LookupError:
                if held.state is not PartsState.DELETED:
                    logger.warning("album %s is no longer on disk", album.id)
                fresh[album.id] = replace(held, state=PartsState.DELETED)
            except (OSError, ValueError):
                failed = replace(held, state=PartsState.UNREADABLE)
                self._readings = {**self._readings, album.id: failed}
                raise
            else:
                fresh[album.id] = self._finished(store)
        self._readings = fresh

    def _finished(self, store: PartStore) -> _Reading:
        """Return the album's finished parts and what their audio files say."""
        ready = tuple(part for part in store.manifest().parts if part.is_ready)
        details = self._reader.read(store.write_target(1).parent, ready)
        return _Reading(ready, details, PartsState.READ)
