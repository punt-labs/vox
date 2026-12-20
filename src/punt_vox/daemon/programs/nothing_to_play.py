"""Say why a ``play`` found nothing to play, in the terms the user asked in."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from collections.abc import Sized

    from punt_vox.daemon.programs.album_id import AlbumId

__all__ = ["NothingToPlay"]


@final
class NothingToPlay:
    """The refusal text for a ``play`` whose selection holds no finished track.

    Each case names what the user can do next: an unknown tag is a different
    query, a matching album with no tracks needs a ``music on``, and an album
    a creation is filling needs only a wait.
    """

    __slots__ = ()

    @staticmethod
    def for_query(matches: Sized) -> str:
        """Return why a tag ``play`` over ``matches`` albums has nothing to play."""
        count = len(matches)
        if not count:
            return "no albums match the selection"
        albums = "1 album matches" if count == 1 else f"{count} albums match"
        return f"{albums}, but none has a finished track"

    @staticmethod
    def for_album(album_id: AlbumId, *, being_made: bool) -> str:
        """Return why the album ``album_id``, with no finished track, cannot play."""
        if being_made:
            return (
                f"album {album_id.value!r} has no finished tracks yet;"
                " its tracks are being made"
            )
        return f"album {album_id.value!r} has no finished tracks and none is being made"
