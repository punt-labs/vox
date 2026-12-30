"""``PlayerView`` -- voxd's one active source projected onto the player scene.

The view is the object the Z model ``docs/vox-music-player-transport.tex`` pins. It
is a mode (idle, playing, paused, or stopped because mpv cannot sound it) with what
plays, where in it playback is, and what is wrong. Its constructor enforces the modelled
invariant, so an inconsistent view cannot be built: a source is present exactly when
the mode is not idle, and so is a cursor, unless the part
has left its album and has no position. A paused source is held: neither torn down nor
progressing.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.playback_fault import PlaybackFaultKind
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.music_player.album_names import AlbumNames

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.programs.playback_position import PlaybackPosition
    from punt_vox.core.types.programs.status import ProgramStatus
    from punt_vox.core.types.programs.status_views import NowPlaying
    from punt_vox.daemon.programs.album_details import AlbumDetails
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["PlayerMode", "PlayerView", "PlayingSource"]


class PlayerMode(StrEnum):
    """The player's modes: nothing loaded, or a source that plays, waits or cannot."""

    IDLE = "idle"
    PLAYING = "playing"
    PAUSED = "paused"
    STOPPED = "stopped"  # a source is loaded, but mpv is gone for good

    @property
    def is_active(self) -> bool:
        """Return whether a source is loaded in this mode."""
        return self is not PlayerMode.IDLE

    @property
    def takes_controls(self) -> bool:
        """Return whether pause, resume, previous and next do anything."""
        return self in (PlayerMode.PLAYING, PlayerMode.PAUSED)


@final
@dataclass(frozen=True, slots=True)
class PlayingSource:
    """What plays: one album, or several under one name."""

    handle: str  # the daemon's own name for the source, which outlives the album
    name: str  # the name the window shows
    album: AlbumId | None  # None when several albums play: no one album is meant
    cover: Path | None = None  # None when it has no picture, or none is read yet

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

    # ``known`` is None when nothing played before.
    def or_known(self, known: Self | None) -> Self:
        """Return ``known`` if it is this same album and this no longer finds it.

        An album that left the catalog has not left the speakers.
        """
        if known is None or known.handle != self.handle:
            return self
        return known if self.album is None and known.album is not None else self


@final
@dataclass(frozen=True, slots=True)
class PlayerView:
    """The projection of the one active source: mode, source, and cursor."""

    mode: PlayerMode
    source: PlayingSource | None  # what is active, None when idle
    # The "Part N of M" cursor: None when idle, or while the part is unlisted.
    now_playing: NowPlaying | None
    # True while the part that is loaded is no longer in its album. It has no place
    # there, so there is no cursor: its old number is another part's by now.
    unlisted: bool = False
    # What is wrong with playback or else with the saved settings, in the daemon's
    # words; empty when nothing is.
    trouble: str = ""
    # How far into the part playback is; None when idle or when nobody knows.
    position: PlaybackPosition | None = None
    # How what plays is played, and with nothing playing how the next album will be.
    settings: PlaybackSettings = field(default_factory=PlaybackSettings)
    has_next: bool = False  # True while next would move to another track
    # False while a skip has nothing to move: mpv is not there, or the track that is
    # paused cannot be played.
    can_skip: bool = True

    def __post_init__(self) -> None:
        """Enforce: active <=> a source <=> either a cursor or an unlisted part."""
        active = self.mode.is_active
        has_part = (self.now_playing is not None) != self.unlisted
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

    def covered(self, details: AlbumDetails) -> Self:
        """Return the view with the cover of the current track, or of its album."""
        if self.source is None:
            return self
        cursor = self.now_playing
        cover = details.cover_of(None if cursor is None else cursor.index)
        return replace(self, source=replace(self.source, cover=cover))

    @classmethod
    def idle(cls) -> Self:
        """Return the idle view -- nothing playing."""
        return cls(mode=PlayerMode.IDLE, source=None, now_playing=None)

    def following(self, status: ProgramStatus, albums: tuple[Album, ...]) -> Self:
        """Return the view of ``status``, given that this was the view before it.

        The view before matters in one case. When the files of the playing album are
        deleted the part that is loaded sounds on to its end, or stays paused, but
        the catalog has no name for the album any more. Until the sound stops, the
        view keeps the name it last knew of that source.
        """
        cursor, mode = status.now_playing, self._mode_of(status)
        trouble = self._trouble_of(status)
        if status.name is None or (cursor is None and not status.unlisted):
            return replace(self.idle(), trouble=trouble, settings=status.settings)
        source = PlayingSource.named(status.name.value, albums)
        return replace(
            self,
            mode=mode,
            source=source.or_known(self.source),
            now_playing=cursor,
            unlisted=status.unlisted,
            trouble=trouble,
            position=status.position,
            settings=status.settings,
            has_next=status.has_next,
            can_skip=self._can_skip(status),
        )

    @staticmethod
    def _mode_of(status: ProgramStatus) -> PlayerMode:
        """Return the mode of a loaded source.

        While mpv is down but may come back, a source keeps its mode: a pause, a
        resume or a step given then is what mpv does when it is back.
        """
        fault = status.playback_error
        if fault is not None and fault.kind is PlaybackFaultKind.PLAYER_FAILED:
            return PlayerMode.STOPPED
        return PlayerMode.PAUSED if status.paused else PlayerMode.PLAYING

    @staticmethod
    def _can_skip(status: ProgramStatus) -> bool:
        """Return whether a track is open that a skip can move in.

        A track that cannot be played gives way to the next one, unless it is paused.
        """
        fault = status.playback_error
        if fault is None:
            return True
        is_stuck = status.paused and fault.kind is PlaybackFaultKind.TRACK_ERROR
        return not (fault.kind.is_silent or is_stuck)

    @staticmethod
    def _trouble_of(status: ProgramStatus) -> str:
        """Return the words for the fault, or else for settings that are not saved."""
        fault = status.playback_error
        if fault is None:
            return status.settings_warning or ""
        return f"stopped: {fault.reason}" if fault.kind.is_silent else fault.reason
