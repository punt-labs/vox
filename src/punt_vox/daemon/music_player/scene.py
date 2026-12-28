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

from punt_vox.daemon.music_player.album_table import (
    CURRENT_ROW,
    DETAIL,
    NAME,
    STATUS_LINES,
    AlbumTable,
)
from punt_vox.daemon.music_player.now_playing_block import NowPlayingBlock
from punt_vox.daemon.music_player.one_line import STATUS_ROOM, OneLine
from punt_vox.daemon.music_player.parts_store import PartsState
from punt_vox.daemon.music_player.playback_notice import PlaybackNotice
from punt_vox.daemon.music_player.tab_bar import TabBar
from punt_vox.daemon.music_player.transport_row import TransportRow
from punt_vox.daemon.music_player.wire import MusicTab

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.part_entry import PartEntry

__all__ = ["AlbumListScene", "PlayingTab"]

_SCENE_ID = "vox.music"
_TITLE = "Music"
# The size the window opens at; the user's own resize is kept after that. Lux
# covers the top of a frame taller than the screen, so this fits a small laptop.
_SIZE = (688, 680)
_COVER: Final = 300  # the side of the cover, a square
# The blanks left and right of the controls that centre them at the width the window
# opens at and the text size it was designed for.
_ACROSS_WINDOW: Final = (14, 1)
_BESIDE_COVER: Final = (5, 2)
# What the Playing tab says when it has no part to list.
_NO_PARTS: Final = {
    PartsState.UNREAD: "Reading the tracks…",
    PartsState.READ: "No finished tracks",
    PartsState.UNREADABLE: "The tracks can't be read; trying again",
    PartsState.DELETED: "The album's files were deleted",
}


@final
@dataclass(frozen=True, slots=True)
class PlayingTab:
    """List the playing album's parts, or say that several albums play.

    The rows cannot be clicked: a click that played one part would be a command the
    daemon does not have.
    """

    view: PlayerView
    parts: tuple[PartEntry, ...]
    state: PartsState  # why there are these parts, or none

    def children(self) -> tuple[dict[str, object], ...]:
        """Return the one element the tab shows."""
        if self.view.album is None:
            return (self._several(),)
        return (self._table(),)

    @staticmethod
    def _several() -> dict[str, object]:
        """Return the line shown for a selection, whose parts the status omits."""
        return TextElement(
            id="music.playing.several",
            content="Playing the tracks of several albums.",
            style="caption",
        ).to_dict()

    def _table(self) -> dict[str, object]:
        """Return the parts in playing order, numbered as the position line counts.

        Most albums record no lengths, and a column of blanks says nothing, so the
        Length column is there only when a part has one. The two shapes have their
        own ids: a table whose columns changed under it is a new table to lux.
        """
        timed = any(part.duration_ms is not None for part in self.parts)
        columns = ["#", "File", "Length"] if timed else ["#", "File"]
        rows = [self._row(n, part) for n, part in enumerate(self.parts, 1)]
        if not rows:
            # In a row, so that parts arriving are a patch and move nothing.
            rows = [["", _NO_PARTS[self.state]]]
        return {
            "kind": "table",
            "id": "music.playing.timed" if timed else "music.playing",
            "columns": columns,
            "rows": [row[: len(columns)] for row in rows],
            "key_column": 0,
            "column_widths": [42, 465, 82] if timed else [40, 548],
            "column_align": ["left", "left", "right"][: len(columns)],
            "column_colors": [DETAIL, NAME, DETAIL][: len(columns)],
            "cell_styles": self._marks(len(columns)),
            "scroll_reserve_lines": STATUS_LINES,
            "flags": ["borders", "row_bg", "resizable"],
        }

    def _marks(self, columns: int) -> list[dict[str, object]]:
        """Return the styles that mark the current part's row.

        lux refuses a style for a row the table does not hold, which is what the
        current part's row is until the parts have been read. A part that left the
        album has no cursor, and so no row.
        """
        cursor = self.view.now_playing
        if cursor is None or cursor.index > len(self.parts):
            return []
        return [
            {"row_id": str(cursor.index), "column": column, **CURRENT_ROW}
            for column in range(columns)
        ]

    @staticmethod
    def _row(number: int, part: PartEntry) -> list[object]:
        """Return one part's cells; an unrecorded length is blank."""
        if part.duration_ms is None:
            return [number, part.file, ""]
        minutes, seconds = divmod(round(part.duration_ms / 1000), 60)
        hours, minutes = divmod(minutes, 60)
        length = f"{hours}:{minutes:02}" if hours else f"{minutes}"
        return [number, part.file, f"{length}:{seconds:02}"]


@final
@dataclass(frozen=True, slots=True)
class AlbumListScene:
    """Project the catalog and the player view onto the ``vox.music`` scene.

    The :class:`PlaybackNotice` is a transient warning on a line of its own under the
    tabs, so it moves nothing; when silent (the default) the line is empty,
    so the scene shape is the same whether or not a click failed. It is a value the
    projection carries, never a flag on the view, so :class:`PlayerView`'s invariants
    stay untouched -- and the projection stays a pure function of ``(albums,
    view, parts, parts_state, notice, row_clicks)``.
    """

    FRAME_ID: ClassVar[str] = _SCENE_ID
    STATUS_ID: ClassVar[str] = "music.status"

    albums: tuple[Album, ...]
    view: PlayerView
    parts: tuple[PartEntry, ...] = ()  # the playing album's, as last read from disk
    parts_state: PartsState = PartsState.UNREAD
    notice: PlaybackNotice = field(default_factory=PlaybackNotice.silent)
    row_clicks: int = 0  # goes up by one with each click on an album row

    def render_request(self) -> RenderRequest:
        """Return the whole scene: what plays, the controls, the tabs."""
        elements: list[dict[str, object]] = [
            *self._header(),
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

    def _header(self) -> list[dict[str, object]]:
        """Return what plays and the controls, to the right of the cover if any."""
        lines = NowPlayingBlock(self.view, self.albums).elements()
        cover = self.view.cover
        if cover is None:
            return [*lines, self._centred(_ACROSS_WINDOW)]
        picture: dict[str, object] = {
            "kind": "image",
            "id": "music.cover",
            "path": str(cover),
            "width": _COVER,
            "height": _COVER,
        }
        controls = self._centred(_BESIDE_COVER)
        beside = self._group("music.beside", "rows", [*lines, controls])
        return [self._group("music.header", "columns", [picture, beside])]

    def _centred(self, blanks: tuple[int, int]) -> dict[str, object]:
        """Return the controls between two columns of blanks that centre them.

        Lux has no way to centre a drawing: it paints one at the left of its column.
        It does share a row's width between its columns by what each needs, a text by
        its length and a drawing by a fixed amount. So the controls stay near the
        middle, but not exactly in it, at other widths and text sizes.
        """
        left, right = (
            TextElement(id=f"music.{side}", content=" " * count).to_dict()
            for side, count in zip(("left", "right"), blanks, strict=True)
        )
        row = [left, TransportRow(self.view).to_dict(), right]
        return self._group("music.controls", "columns", row)

    @staticmethod
    def _group(
        group_id: str, layout: str, children: list[dict[str, object]]
    ) -> dict[str, object]:
        return {
            "kind": "group",
            "id": group_id,
            "layout": layout,
            "children": children,
        }

    def _tabs(self) -> tuple[tuple[MusicTab, tuple[dict[str, object], ...]], ...]:
        """Return the Music tab and, rightmost, the Playing tab while something plays.

        A paused source keeps its tab, and several albums have one as one does.
        """
        table = AlbumTable(self.albums, self.view.album, self.row_clicks)
        music = (MusicTab.MUSIC, (table.to_dict(),))
        if not self.view.mode.is_active:
            return (music,)
        playing = PlayingTab(self.view, self.parts, self.parts_state).children()
        return (music, (MusicTab.PLAYING, playing))
