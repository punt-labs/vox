"""``PlayerView`` -- voxd's one active source projected onto the player scene.

The view is the object the Z model ``docs/vox-music-player-transport.tex`` pins. It
is a three-mode value (idle, playing or paused) carrying what plays and where in it
playback is. Its constructor enforces the modelled invariant, so an inconsistent view
cannot be built: a source is present exactly when the mode is playing or paused, and
so is a cursor, unless the part has left its album and has no position. A paused source
is held: neither torn down nor progressing.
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

    # ``known`` is None when nothing was known of the source before.
    def or_known(self, known: Self | None) -> Self:
        """Return ``known`` if it is an album and this no longer finds it.

        An album that left the catalog has not left the speakers.
        """
        lost = self.album is None and known is not None and known.album is not None
        return known if known is not None and lost else self


@final
@dataclass(frozen=True, slots=True)
class PlayerView:
    """The projection of the one active source: mode, source, and cursor."""

    mode: PlayerMode
    source: PlayingSource | None  # what is active, None when idle
    # The "Part N of M" cursor: None when idle, or when an unlisted part has none.
    now_playing: NowPlaying | None
    # True while the part that is loaded is no longer in its album. A cursor is then
    # the last one known: words to show, not a place among the album's parts.
    unlisted: bool = False

    def __post_init__(self) -> None:
        """Enforce: active <=> a source <=> a cursor, or an unlisted part."""
        active = self.mode.is_active
        has_part = self.now_playing is not None or self.unlisted
        if active != (self.source is not None) or active != has_part:
            msg = (
                "inconsistent PlayerView: mode, source, and now_playing must agree "
                f"(mode={self.mode}, source={self.source}, "
                f"now_playing={self.now_playing}, unlisted={self.unlisted})"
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

        The view before matters in one case. When the files of the playing part or
        album are deleted the part sounds on to the end, but the daemon has no
        position for it any more, and for an album no name. Until the sound stops,
        the view keeps the name and position it last knew of that source.
        """
        if status.name is None or self._has_stopped(status):
            return self.idle()
        handle, cursor = status.name.value, status.now_playing
        before = self._if_of(handle)
        return replace(
            self,
            mode=PlayerMode.PAUSED if status.paused else PlayerMode.PLAYING,
            source=PlayingSource.named(handle, albums).or_known(before.source),
            now_playing=cursor or before.now_playing,
            unlisted=cursor is None,
        )

    def _if_of(self, handle: str) -> Self:
        """Return this view if ``handle`` names its source, and the idle one if not."""
        same = self.source is not None and self.source.handle == handle
        return self if same else self.idle()

    @staticmethod
    def _has_stopped(status: ProgramStatus) -> bool:
        """Return whether the daemon says its source ran out of parts to play."""
        fault = status.playback_error
        out = fault is not None and fault.kind is PlaybackFaultKind.NOTHING_TO_PLAY
        return out and status.now_playing is None
