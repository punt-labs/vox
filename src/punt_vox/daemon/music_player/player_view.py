"""``PlayerView`` -- voxd's one active source projected onto the player scene.

The view is the object the Z model ``docs/vox-music-player-transport.tex`` pins. It
is a three-mode value (idle, one album playing, or one album paused) carrying the
active album's catalog id and the now-playing cursor, built from a
:class:`ProgramStatus` and the current catalog. Its constructor enforces the
modelled invariants so an inconsistent view cannot be built:

* **T1** at most one album active -- ``album`` is a single id or ``None``.
* **T2** now-playing present iff active -- ``mode`` is ``playing`` or ``paused``
  exactly when an album is present, with either a cursor or ``unlisted``: a track
  that left the album while it was loaded still sounds, but has no position.
* **T7** a played album is catalogued -- :meth:`from_status` only names an album it
  matched in the catalog, so the view never reports an unknown album.

The ``paused`` mode represents a held source that is neither torn
down (``idle``) nor progressing (``playing``). The glyph the transport shows is a
pure function of the mode (:meth:`is_active`, and the scene's own derivation).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.core.types.programs.status import ProgramStatus
    from punt_vox.core.types.programs.status_views import NowPlaying
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["PlayerMode", "PlayerView"]


class PlayerMode(StrEnum):
    """The player's three modes: nothing playing, one album playing, or paused."""

    IDLE = "idle"
    PLAYING = "playing"
    PAUSED = "paused"

    @property
    def is_active(self) -> bool:
        """Return whether an album is active in this mode (playing or paused)."""
        return self is not PlayerMode.IDLE


@final
@dataclass(frozen=True, slots=True)
class PlayerView:
    """The projection of the one active source: mode, album (<=1), and cursor."""

    mode: PlayerMode
    album: AlbumId | None  # the single catalogued album active, None when idle
    # The "Part N of M" cursor, None when idle or when the track is unlisted.
    now_playing: NowPlaying | None
    # True while the loaded track is no longer in the album.
    unlisted: bool = False

    def __post_init__(self) -> None:
        """Enforce T2: active <=> an album is present <=> a cursor or ``unlisted``."""
        active = self.mode.is_active
        has_cursor = self.now_playing is not None
        loaded = has_cursor or self.unlisted
        both = has_cursor and self.unlisted
        if both or active != (self.album is not None) or active != loaded:
            msg = (
                "inconsistent PlayerView: mode, album, and now_playing must agree "
                f"(mode={self.mode}, album={self.album}, "
                f"now_playing={self.now_playing}, unlisted={self.unlisted})"
            )
            raise ValueError(msg)

    @classmethod
    def idle(cls) -> Self:
        """Return the idle view -- nothing playing (T2 in its empty shape)."""
        return cls(mode=PlayerMode.IDLE, album=None, now_playing=None)

    @classmethod
    def from_status(cls, status: ProgramStatus, albums: tuple[Album, ...]) -> Self:
        """Project the daemon status onto the view against the current catalog.

        The view is ``playing`` or ``paused`` only when the daemon reports a loaded
        track *and* the active source resolves to exactly one catalogued album
        (T7); ``status.paused`` picks between the two active modes. A radio that
        spans several albums, or any source the catalog does not name, reads as idle
        here -- the player scene models single-album playback, not the generative
        radio.
        """
        if status.now_playing is None and not status.unlisted:
            return cls.idle()
        album = cls._playing_album(status, albums)
        if album is None:
            return cls.idle()
        mode = PlayerMode.PAUSED if status.paused else PlayerMode.PLAYING
        return cls(
            mode=mode,
            album=album.id,
            now_playing=status.now_playing,
            unlisted=status.unlisted,
        )

    @staticmethod
    def _playing_album(
        status: ProgramStatus, albums: tuple[Album, ...]
    ) -> Album | None:
        """Return the one catalogued album backing the status, or None.

        The active source's status handle is the album's directory locator (both a
        single-album replay and a generate Program report it), so a locator match
        against the catalog names the playing album; no match means a multi-album
        radio or a source outside the catalog.
        """
        name = status.name
        if name is None:
            return None
        return next((a for a in albums if a.locator == name.value), None)
