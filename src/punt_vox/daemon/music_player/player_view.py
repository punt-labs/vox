"""``PlayerView`` -- voxd's one active source projected onto the player scene.

The view is the object the Z model ``docs/vox-music-player-transport.tex`` pins. It
is a three-mode value (idle, playing or paused) carrying what plays and where in it
playback is. Its constructor enforces the modelled invariant, so an inconsistent view
cannot be built: a source and a cursor are present exactly when the mode is playing or
paused. A paused source is held: neither torn down nor progressing.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.playback_fault import PlaybackFaultKind
from punt_vox.daemon.music_player.album_names import AlbumNames

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.programs.status import ProgramStatus
    from punt_vox.core.types.programs.status_views import NowPlaying
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["PlayerMode", "PlayerView", "PlayingSource"]


class PlayerMode(StrEnum):
    """The player's three modes: nothing playing, something playing, or paused."""

    IDLE = "idle"
    PLAYING = "playing"
    PAUSED = "paused"

    @property
    def is_active(self) -> bool:
        """Return whether something is active in this mode (playing or paused)."""
        return self is not PlayerMode.IDLE


@final
@dataclass(frozen=True, slots=True)
class PlayingSource:
    """What plays: one album, or several under one name."""

    handle: str  # the daemon's own name for the source, which outlives the album
    name: str  # the name the window shows
    album: AlbumId | None  # None when several albums play: no one album is meant
    cover: Path | None = None  # None when it has no picture, as today's albums do

    @classmethod
    def named(cls, handle: str, albums: tuple[Album, ...]) -> Self:
        """Return the source ``handle`` names.

        An album's handle is its directory locator, so the album whose locator
        matches is the one that plays. A handle no album has is a selection that
        spans several.
        """
        album = next((a for a in albums if a.locator == handle), None)
        if album is None:
            return cls(handle, "Several albums", None)
        return cls(handle, AlbumNames(albums).friendly(album), album.id)


@final
@dataclass(frozen=True, slots=True)
class PlayerView:
    """The projection of the one active source: mode, source, and cursor."""

    mode: PlayerMode
    source: PlayingSource | None  # what is active, None when idle
    now_playing: NowPlaying | None  # the "Part N of M" cursor, None when idle

    def __post_init__(self) -> None:
        """Enforce: active <=> a source is present <=> a cursor is present."""
        active = self.mode.is_active
        if active != (self.source is not None) or active != (
            self.now_playing is not None
        ):
            msg = (
                "inconsistent PlayerView: mode, source, and now_playing must agree "
                f"(mode={self.mode}, source={self.source}, "
                f"now_playing={self.now_playing})"
            )
            raise ValueError(msg)

    @property
    def album(self) -> AlbumId | None:
        """Return the one album that plays; ``None`` when idle or when several do."""
        return None if self.source is None else self.source.album

    @property
    def cover(self) -> Path | None:
        """Return the picture of what plays; ``None`` when idle or without one."""
        return None if self.source is None else self.source.cover

    @classmethod
    def idle(cls) -> Self:
        """Return the idle view -- nothing playing."""
        return cls(mode=PlayerMode.IDLE, source=None, now_playing=None)

    def following(self, status: ProgramStatus, albums: tuple[Album, ...]) -> Self:
        """Return the view of ``status``, given that this was the view before it.

        The view before matters in one case. When the files of the playing album are
        deleted its part sounds on to the end, but the daemon can say neither the
        album's name nor the position any more. Until the sound stops, the view
        keeps the name and position it last knew.
        """
        if status.name is None:
            return self.idle()
        mode = PlayerMode.PAUSED if status.paused else PlayerMode.PLAYING
        handle = status.name.value
        known = self.source is not None and self.source.handle == handle
        if status.now_playing is None:
            sounding = known and not self._has_stopped(status)
            return replace(self, mode=mode) if sounding else self.idle()
        named = PlayingSource.named(handle, albums)
        # A known album no longer in the catalog left the catalog, not the speakers.
        gone = known and self.album is not None and named.album is None
        source = self.source if gone else named
        return replace(self, mode=mode, source=source, now_playing=status.now_playing)

    @staticmethod
    def _has_stopped(status: ProgramStatus) -> bool:
        """Return whether the daemon says its source ran out of parts to play."""
        fault = status.playback_error
        return fault is not None and fault.kind is PlaybackFaultKind.NOTHING_TO_PLAY
