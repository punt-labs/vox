"""``CountStore`` -- the last-known ready-track counts per album.

Split out of :class:`~punt_vox.daemon.music_player.track_count_cache.
TrackCountCache`, which decides *when* to read disk (a dispatch, a lock, a
deadline, an announcement). This holds what a read returns and knows nothing
about threads, event loops or timeouts.

Writes need no ordering rule: every read runs on the cache's one worker thread,
and a new read is not scheduled while an earlier one is still running, so reads
finish in the order they started. A write replaces the whole mapping in one
assignment, which readers on other threads see either before or after, never
half done.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_id import AlbumId

__all__ = ["CountStore"]


@final
class CountStore:
    """Ready-track counts per album, replaced wholesale by each read."""

    _counts: dict[AlbumId, int]
    __slots__ = ("_counts",)

    def __new__(cls) -> Self:
        """Create a count store."""
        self = super().__new__(cls)
        self._counts = {}
        return self

    def get(self, album_id: AlbumId) -> int:
        """Return the last-known count for ``album_id``, or zero.

        An album this store has never seen reads as zero, matching a
        genuinely fresh album before its first Part lands, so an unrefreshed
        row looks identical to a real empty one rather than carrying some
        other placeholder (PY-TS-14: the *absence* of a count and a
        *genuine* zero are meant to render the same way; there is no third
        state a caller could distinguish them by, nor would one be useful
        here).
        """
        return self._counts.get(album_id, 0)

    def replace(self, counts: dict[AlbumId, int]) -> None:
        """Replace every count with *counts*."""
        self._counts = counts
