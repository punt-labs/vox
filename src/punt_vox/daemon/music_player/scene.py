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
from typing import TYPE_CHECKING, ClassVar, Final, final

from punt_lux.wire.model import TextElement
from punt_lux.wire.operations import FrameFlags, FrameSpec, RenderRequest

from punt_vox.core.types.programs.playback_position import clock_time
from punt_vox.daemon.music_player.album_table import (
    STATUS_LINES,
    AlbumTable,
)
from punt_vox.daemon.music_player.one_line import STATUS_ROOM, OneLine
from punt_vox.daemon.music_player.parts_store import PartsState
from punt_vox.daemon.music_player.playback_notice import PlaybackNotice
from punt_vox.daemon.music_player.player_header import PlayerHeader
from punt_vox.daemon.music_player.tab_bar import TabBar
from punt_vox.daemon.music_player.window_look import PALETTES, Palette, WindowLook
from punt_vox.daemon.music_player.window_size import WINDOW_WIDTH
from punt_vox.daemon.music_player.wire import (
    ROW_EVENT,
    MusicTab,
    MusicTopic,
    TrackRow,
    unseen,
)

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.track_details import TrackDetails

__all__ = ["AlbumListScene", "PlayingTab"]

_SCENE_ID = "vox.music"
_TITLE = "Music"
# The size the window opens at, its frame included; the user's own resize is kept after
# that. On a screen too low for it lux makes it as tall as the screen has room for, and
# the table shows fewer rows.
_SIZE = (WINDOW_WIDTH, 932)
# What the Playing tab says when it has no track to list.
_NO_PARTS: Final = {
    PartsState.UNREAD: "Reading the tracks…",
    PartsState.READ: "No finished tracks",
    PartsState.UNREADABLE: "The tracks can't be read; trying again",
    PartsState.DELETED: "The album's files were deleted",
}


@final
@dataclass(frozen=True, slots=True)
class _Column:
    """One column of the Playing table, with a cell for every row."""

    heading: str
    width: float  # its share of the width of the table
    cells: tuple[object, ...]
    is_name: bool = False  # and so brighter than the rest
    align: str = "left"
    mark: str = ""  # what it adds to the id of a table that has it

    @property
    def is_filled(self) -> bool:
        """Return whether any row has something in this column."""
        return any(self.cells)


@final
@dataclass(frozen=True, slots=True)
class PlayingTab:
    """List the playing album's tracks, or say that several albums play.

    A click on a row publishes ``music.track`` with the row's key, which names the
    track (:class:`TrackRow`).
    """

    view: PlayerView
    tracks: tuple[TrackDetails, ...]
    state: PartsState  # why there are these tracks, or none
    clicks: int = 0  # goes up with each row click, as for the album rows
    palette: Palette = PALETTES["dark"]

    def children(self) -> tuple[dict[str, object], ...]:
        """Return the one element the tab shows."""
        if self.view.album is None:
            return (self._several(),)
        return (self._table(self._keys(self.view.album)),)

    def _keys(self, album: AlbumId) -> tuple[str, ...]:
        """Return the key of each track's row, which shows its number."""
        return tuple(
            TrackRow(album, track.file).key(number, self.clicks)
            for number, track in enumerate(self.tracks, 1)
        )

    @staticmethod
    def _several() -> dict[str, object]:
        """Return the line shown for a selection, whose tracks the status omits."""
        return TextElement(
            id="music.playing.several",
            content="Playing the tracks of several albums.",
            style="caption",
        ).to_dict()

    def _table(self, keys: tuple[str, ...]) -> dict[str, object]:
        """Return the tracks in playing order, numbered as the position line counts.

        Each set of columns has its own id: a table whose columns changed under it is
        a new table to lux.
        """
        columns = self._columns(keys)
        return {
            "kind": "table",
            "id": "music.playing" + "".join(column.mark for column in columns),
            "columns": [column.heading for column in columns],
            "rows": self._rows(columns),
            "key_column": 0,
            "column_widths": [column.width for column in columns],
            "column_align": [column.align for column in columns],
            "column_colors": self._colors(columns),
            "scroll_reserve_lines": STATUS_LINES,
            "flags": ["borders", "row_bg", "resizable"],
            "selection_mode": "single",
            "handlers": [{"event": ROW_EVENT, "publish": [MusicTopic.TRACK.value]}],
            # After the rows that they name, as in the album table.
            "cell_styles": self._marks(keys, len(columns)),
            "selected_row_ids": [],
        }

    def _rows(self, columns: list[_Column]) -> list[list[object]]:
        """Return a row for each track, or one that says why there is none."""
        cells = [column.cells for column in columns]
        rows = [list(row) for row in zip(*cells, strict=True)]
        # lux takes no row without a key, and this one has nothing to show in it.
        return rows or [[unseen(""), _NO_PARTS[self.state]]]

    def _columns(self, keys: tuple[str, ...]) -> list[_Column]:
        """Return the columns, without those that no track has anything for."""
        titles = tuple(track.title for track in self.tracks)
        tempos = tuple(track.tempo_and_key for track in self.tracks)
        tempo = _Column("Tempo and key", 4, tempos, mark=".tempo")
        lengths = tuple(map(self._length, self.tracks))
        length = _Column("Length", 1.4, lengths, align="right", mark=".timed")
        # The name takes the room of the tempo when no track has one.
        name = _Column("Track", 4 if tempo.is_filled else 8, titles, is_name=True)
        optional = [column for column in (tempo, length) if column.is_filled]
        return [_Column("#", 0.7, keys), name, *optional]

    def _colors(self, columns: list[_Column]) -> list[str]:
        """Return each column's colour: the names stand out from what goes with them."""
        palette = self.palette
        return [palette.name if c.is_name else palette.detail for c in columns]

    def _marks(self, keys: tuple[str, ...], columns: int) -> list[dict[str, object]]:
        """Return the styles that mark the current track's row.

        lux refuses a style for a row the table does not hold, which is what the
        current track's row is until the tracks have been read. A track that left the
        album has no cursor, and so no row.
        """
        cursor = self.view.now_playing
        if cursor is None or cursor.index > len(keys):
            return []
        row = {"row_id": keys[cursor.index - 1], **self.palette.current}
        return [{**row, "column": column} for column in range(columns)]

    @staticmethod
    def _length(track: TrackDetails) -> str:
        """Return the track's length, blank when nobody could read it."""
        if track.duration_ms is None:
            return ""
        return clock_time(round(track.duration_ms / 1000))


@final
@dataclass(frozen=True, slots=True)
class AlbumListScene:
    """Project the catalog and the player view onto the ``vox.music`` scene.

    The :class:`PlaybackNotice` is a transient warning on a line of its own under the
    tabs, so it moves nothing; when silent (the default) the line is empty,
    so the scene shape is the same whether or not a click failed. It is a value the
    projection carries, never a flag on the view, so :class:`PlayerView`'s invariants
    stay untouched -- and the projection stays a pure function of ``(albums,
    view, tracks, parts_state, notice, row_clicks, now)`` and the look.
    """

    FRAME_ID: ClassVar[str] = _SCENE_ID
    STATUS_ID: ClassVar[str] = "music.status"

    albums: tuple[Album, ...]
    view: PlayerView
    tracks: tuple[TrackDetails, ...] = ()  # the playing album's, as last read
    parts_state: PartsState = PartsState.UNREAD
    notice: PlaybackNotice = field(default_factory=PlaybackNotice.silent)
    row_clicks: int = 0  # goes up by one with each click on a row
    now: float = 0  # the moment shown, on the clock the position was read by

    def render_request(self, look: WindowLook) -> RenderRequest:
        """Return the whole scene for a window with ``look``.

        That is what plays, the controls and the tabs.
        """
        header = PlayerHeader(self.view, self.albums, self._track(), self.now, look)
        elements: list[dict[str, object]] = [
            *header.elements(),
            TabBar(self._tabs(look.palette)).to_dict(),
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

    def _tabs(
        self, palette: Palette
    ) -> tuple[tuple[MusicTab, tuple[dict[str, object], ...]], ...]:
        """Return the Music tab and, rightmost, the Playing tab while something plays.

        A paused source keeps its tab, and several albums have one as one does.
        """
        table = AlbumTable(self.albums, self.view.album, self.row_clicks, palette)
        music = (MusicTab.MUSIC, (table.to_dict(),))
        if not self.view.mode.is_active:
            return (music,)
        playing = PlayingTab(
            self.view, self.tracks, self.parts_state, self.row_clicks, palette
        ).children()
        return (music, (MusicTab.PLAYING, playing))
