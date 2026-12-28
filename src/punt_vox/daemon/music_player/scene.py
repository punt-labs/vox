"""``AlbumListScene`` -- the pure projection of (catalog, view) onto a lux scene.

Given the catalog's albums and the :class:`PlayerView`, build the ``vox.music`` scene
from top to bottom: what plays, the transport controls, and the tabs. The lux
frame is already titled "Music", so the scene renders no heading of its own.

It is a deterministic, I/O-free function of its inputs: whatever had to be read
from disk was read before, off the render path. The table publishes a click on a
row and the controls publish a click on a control; :class:`LuxSubscription`
receives both.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, final

from punt_lux.wire.model import TextElement
from punt_lux.wire.operations import FrameFlags, FrameSpec, RenderRequest

from punt_vox.daemon.music_player.album_table import AlbumTable
from punt_vox.daemon.music_player.one_line import STATUS_ROOM, OneLine
from punt_vox.daemon.music_player.parts_store import PartsState
from punt_vox.daemon.music_player.playback_notice import PlaybackNotice
from punt_vox.daemon.music_player.player_header import PlayerHeader
from punt_vox.daemon.music_player.playing_tab import PlayingTab
from punt_vox.daemon.music_player.tab_bar import TabBar
from punt_vox.daemon.music_player.wire import MusicTab

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.track_details import TrackDetails

__all__ = ["AlbumListScene"]

_SCENE_ID = "vox.music"
_TITLE = "Music"
# The size the window opens at, its frame included; the user's own resize is kept after
# that. On a screen too low for it lux opens it lower, and the table scrolls.
_SIZE = (688, 932)


@final
@dataclass(frozen=True, slots=True)
class AlbumListScene:
    """Project the catalog and the player view onto the ``vox.music`` scene.

    The :class:`PlaybackNotice` is a transient warning on a line of its own under the
    tabs, so it moves nothing; when silent (the default) the line is empty,
    so the scene shape is the same whether or not a click failed. It is a value the
    projection carries, never a flag on the view, so :class:`PlayerView`'s invariants
    stay untouched -- and the projection stays a pure function of ``(albums,
    view, tracks, parts_state, notice, row_clicks, now)``.
    """

    FRAME_ID: ClassVar[str] = _SCENE_ID
    STATUS_ID: ClassVar[str] = "music.status"

    albums: tuple[Album, ...]
    view: PlayerView
    tracks: tuple[TrackDetails, ...] = ()  # the playing album's, as last read
    parts_state: PartsState = PartsState.UNREAD
    notice: PlaybackNotice = field(default_factory=PlaybackNotice.silent)
    row_clicks: int = 0  # goes up by one with each click on an album row
    now: float = 0  # the moment shown, on the clock the position was read by

    def render_request(self) -> RenderRequest:
        """Return the whole scene: what plays, the controls, the tabs."""
        header = PlayerHeader(self.view, self.albums, self._track(), self.now)
        elements: list[dict[str, object]] = [
            *header.elements(),
            TabBar(self._tabs()).to_dict(),
            self._status(),
        ]
        # The owner ends the frame, so the user's close reaches voxd and the window
        # stays closed through every later change until the Music entry reopens it.
        return RenderRequest(
            scene_id=_SCENE_ID,
            elements=elements,
            title=_TITLE,
            frame=FrameSpec(
                size=_SIZE,
                flags=FrameFlags(floating=True),
                lifetime="owned",
                end_action="owner",
            ),
        )

    def _status(self) -> dict[str, object]:
        """Return the line under the tabs, which never takes a second one.

        A second line would push a scroll bar into the window and move the controls.
        What was cut off is in the tooltip. ``elide`` makes Lux hold the line at a
        width or text size this was not measured for.
        """
        line = OneLine(self._warning())
        shown = line.within(STATUS_ROOM)
        rest = line.text if shown != line.text else ""
        return TextElement(
            id=self.STATUS_ID, content=shown, tooltip=rest, elide=True
        ).to_dict()

    def _warning(self) -> str:
        """Return what the last click failed at, or else what is wrong with playback."""
        if self.notice.message or not self.view.trouble:
            return self.notice.message
        return f"⚠ {self.view.trouble}"

    # None: nothing of the one album is playing, or its tracks are not read yet.
    def _track(self) -> TrackDetails | None:
        """Return the track that plays."""
        cursor = self.view.now_playing
        if cursor is None or cursor.index > len(self.tracks):
            return None
        return self.tracks[cursor.index - 1]

    def _tabs(self) -> tuple[tuple[MusicTab, tuple[dict[str, object], ...]], ...]:
        """Return the Music tab and, rightmost, the Playing tab while something plays.

        A paused source keeps its tab, and several albums have one as one does.
        """
        table = AlbumTable(self.albums, self.view.album, self.row_clicks)
        music = (MusicTab.MUSIC, (table.to_dict(),))
        if not self.view.mode.is_active:
            return (music,)
        playing = PlayingTab(self.view, self.tracks, self.parts_state).children()
        return (music, (MusicTab.PLAYING, playing))
