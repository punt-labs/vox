"""The albums that match one catalog tag query, in playback order."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.selection import Selection

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from punt_vox.daemon.programs.album_tags import PromptFingerprint, TagQuery
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["AlbumTagMatches"]


@final
class AlbumTagMatches:
    """A newest-first set of tag matches whose parts are still read live."""

    __slots__ = ("_albums",)
    _albums: tuple[Album, ...]

    # A query of None matches every album.
    def __new__(cls, albums: Iterable[Album], query: TagQuery | None = None) -> Self:
        """Match by tags and rank by creation time, then by ID."""
        self = super().__new__(cls)
        matches = (a for a in albums if query is None or query.matches(a.manifest.tags))
        self._albums = tuple(sorted(matches, key=cls._recency, reverse=True))
        return self

    @property
    def albums(self) -> tuple[Album, ...]:
        """Return the matching albums, newest first."""
        return self._albums

    def newest(self) -> Album | None:
        """Return the newest matching album, if any."""
        return self._albums[0] if self._albums else None

    def resume(self, fingerprint: PromptFingerprint) -> Album | None:
        """Return the newest match with the same prompt fingerprint, if any."""
        for album in self._albums:
            if album.manifest.prompt_fingerprint == fingerprint:
                return album
        return None

    def select(self) -> Selection:
        """Return a live selection over the matches, newest first."""
        return Selection.live(self._albums)

    @staticmethod
    def _recency(album: Album) -> tuple[datetime, str]:
        """Rank by creation time, then by ID for deterministic ties."""
        return (album.manifest.created, album.id.value)
