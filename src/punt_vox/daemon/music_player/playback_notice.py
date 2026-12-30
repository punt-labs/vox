"""``PlaybackNotice`` -- a transient user-facing status the scene projection carries.

An album the user clicked can fail to play: it vanished from the catalog, cannot be
read, or has no finished tracks. A transport control can fail too. Such a failure
changes no daemon state, so no change signal fires and the scene would otherwise show
nothing at all -- the click would look ignored. The receive leg instead builds a
warning notice and drives a re-push carrying it, and the scene renders it as a
one-line status.

The base :class:`LuxNotice` owns the Null-Object shape (PY-DP-9) -- silence, warning,
equality, and the ``is_present`` predicate. This subclass adds the music-domain
factory constructors that phrase every warning in one place, so the player only
decides *when* to raise one. The notice is a *value the scene carries*, never a flag
on the :class:`PlayerView`, so the modelled view invariants stay untouched.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.lux_common import LuxNotice
from punt_vox.daemon.music_player.album_names import AlbumNames
from punt_vox.daemon.music_player.one_line import STATUS_ROOM, OneLine
from punt_vox.daemon.music_player.wire import TransportControl, seen
from punt_vox.daemon.programs.nothing_to_play import PlayRefusal

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["PlaybackNotice"]

_DELETED: Final = " — its files were deleted"
# What follows "couldn't play <album>"; a fault has no reason a user could act on.
_REASONS: Final = {
    PlayRefusal.UNREADABLE: " — it can't be read",
    PlayRefusal.EMPTY: " — it has no finished tracks",
    PlayRefusal.BEING_MADE: " — its first track is still being made",
    PlayRefusal.MISSING: _DELETED,
    PlayRefusal.NO_TRACK: " — that track is gone",
    PlayRefusal.FAULT: "",
}

# What follows "couldn't".
_ACTIONS: Final = {
    TransportControl.PREV: "go to the previous track",
    TransportControl.PAUSE: "pause",
    TransportControl.RESUME: "resume",
    TransportControl.NEXT: "go to the next track",
    TransportControl.BACK: "go back 10 seconds",
    TransportControl.FORWARD: "go forward 10 seconds",
    TransportControl.SHUFFLE_ON: "turn shuffle on",
    TransportControl.SHUFFLE_OFF: "turn shuffle off",
    TransportControl.REPEAT_ON: "turn repeat on",
    TransportControl.REPEAT_OFF: "turn repeat off",
    TransportControl.SLOWER: "change the speed",
    TransportControl.NORMAL_SPEED: "change the speed",
    TransportControl.FASTER: "change the speed",
}


@final
class PlaybackNotice(LuxNotice):
    """The music player's :class:`LuxNotice` -- silent, or one of the named warnings."""

    __slots__ = ()

    @classmethod
    def play_failed(
        cls, album: AlbumId, reason: PlayRefusal, albums: tuple[Album, ...]
    ) -> Self:
        """Return the warning for an album that did not play, and why.

        The album goes by the name its row shows, and by its id when the catalog has
        no row for it.
        """
        match = next((a for a in albums if a.id == album), None)
        name = album.value if match is None else AlbumNames(albums).friendly(match)
        return cls._not_played(name, _REASONS[reason])

    @classmethod
    def control_failed(cls, control: TransportControl) -> Self:
        """Return the warning for a transport control that failed."""
        return cls.warning(f"⚠ couldn't {_ACTIONS[control]}")

    @classmethod
    def setting_unsaved(cls, warning: str) -> Self:
        """Return voxd's ``warning`` that a restart may undo a changed setting."""
        return cls.warning(f"⚠ {warning}")

    @classmethod
    def resolve_failed(cls, anchor: str) -> Self:
        """Return the warning for a play whose anchor names no catalogued album.

        The click carried a real name -- a row the user just saw -- but the
        catalog no longer holds it (a vanished album, or a stale row cache the
        click resolved against). Different from :meth:`play_failed`, which
        names an already-resolved album that refused to play; here nothing
        resolved in the first place, so the message names the anchor text the
        user clicked, not an album id. What a row's key hides is left off.
        """
        return cls._not_played(seen(anchor), _DELETED)

    @classmethod
    def _not_played(cls, name: str, reason: str) -> Self:
        """Return the warning on one line: a long name is cut, the reason never."""
        start = "⚠ couldn't play "
        room = STATUS_ROOM - OneLine(start + reason).width
        return cls.warning(f"{start}{OneLine(name).within(room)}{reason}")
