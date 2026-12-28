"""Say why a ``play`` found nothing to play, in the terms the user asked in."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final, final

from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from collections.abc import Sized

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.selection import Selection

__all__ = ["AlbumNotPlayableError", "NothingToPlay", "PlayRefusal"]


class PlayRefusal(StrEnum):
    """Why one album did not start playing."""

    UNREADABLE = "unreadable"
    EMPTY = "empty"
    BEING_MADE = "being_made"
    MISSING = "missing"
    NO_TRACK = "no_track"  # the album can play, but not the track asked for
    # Something other than the album failed; no refusal by the daemon carries it.
    FAULT = "fault"


# What a person reads for a refusal that needs no further cause.
_TEXTS: Final = {
    PlayRefusal.UNREADABLE: "could not read album {!r}",
    PlayRefusal.EMPTY: "album {!r} has no finished tracks and none is being made",
    PlayRefusal.BEING_MADE: (
        "album {!r} has no finished tracks yet; its tracks are being made"
    ),
    PlayRefusal.MISSING: "no album with id {!r}",
    PlayRefusal.NO_TRACK: "album {!r} cannot play that track",
    PlayRefusal.FAULT: "could not play album {!r}",
}


@final
@dataclass(eq=False)
class AlbumNotPlayableError(ValueError):
    """The album asked for has nothing to play now; ``reason`` says why."""

    album: AlbumId
    reason: PlayRefusal
    cause: str = ""  # replaces the usual text when something more exact is known

    def __str__(self) -> str:
        return self.cause or _TEXTS[self.reason].format(self.album.value)


@final
class NothingToPlay:
    """The refusal of a ``play`` whose selection holds no finished track.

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
    def for_album(
        album: Album, selection: Selection, *, being_made: bool
    ) -> AlbumNotPlayableError:
        """Return why ``album``, whose ``selection`` came up empty, cannot play."""
        fault = selection.read_fault()
        if fault is not None:
            return AlbumNotPlayableError(album.id, PlayRefusal.UNREADABLE, fault)
        try:
            album.read()
        except AlbumNotFoundError:
            gone = f"album {album.id.value!r} is gone: its files were deleted"
            return AlbumNotPlayableError(album.id, PlayRefusal.MISSING, gone)
        reason = PlayRefusal.BEING_MADE if being_made else PlayRefusal.EMPTY
        return AlbumNotPlayableError(album.id, reason)
