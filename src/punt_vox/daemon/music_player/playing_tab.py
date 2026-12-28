"""``PlayingTab`` -- the tracks of the album that plays, with the current one marked."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final

from punt_lux.wire.model import TextElement

from punt_vox.daemon.music_player.album_table import (
    CURRENT_ROW,
    DETAIL,
    NAME,
    STATUS_LINES,
)
from punt_vox.daemon.music_player.parts_store import PartsState
from punt_vox.daemon.music_player.track_time import clock_time

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.player_view import PlayerView
    from punt_vox.daemon.programs.track_details import TrackDetails

__all__ = ["PlayingTab"]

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
    color: str = DETAIL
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

    The rows cannot be clicked: a click that played one track would be a command the
    daemon does not have.
    """

    view: PlayerView
    tracks: tuple[TrackDetails, ...]
    state: PartsState  # why there are these tracks, or none

    def children(self) -> tuple[dict[str, object], ...]:
        """Return the one element the tab shows."""
        if self.view.album is None:
            return (self._several(),)
        return (self._table(),)

    @staticmethod
    def _several() -> dict[str, object]:
        """Return the line shown for a selection, whose tracks the status omits."""
        return TextElement(
            id="music.playing.several",
            content="Playing the tracks of several albums.",
            style="caption",
        ).to_dict()

    def _table(self) -> dict[str, object]:
        """Return the tracks in playing order, numbered as the position line counts.

        Each set of columns has its own id: a table whose columns changed under it is
        a new table to lux.
        """
        columns = self._columns()
        return {
            "kind": "table",
            "id": "music.playing" + "".join(column.mark for column in columns),
            "columns": [column.heading for column in columns],
            "rows": self._rows(columns),
            "key_column": 0,
            "column_widths": [column.width for column in columns],
            "column_align": [column.align for column in columns],
            "column_colors": [column.color for column in columns],
            "cell_styles": self._marks(len(columns)),
            "scroll_reserve_lines": STATUS_LINES,
            "flags": ["borders", "row_bg", "resizable"],
        }

    def _rows(self, columns: list[_Column]) -> list[list[object]]:
        """Return a row for each track, or one that says why there is none."""
        cells = [column.cells for column in columns]
        rows = [list(row) for row in zip(*cells, strict=True)]
        return rows or [["", _NO_PARTS[self.state]]]

    def _columns(self) -> list[_Column]:
        """Return the columns, without those that no track has anything for."""
        numbers = tuple(range(1, len(self.tracks) + 1))
        titles = tuple(track.title for track in self.tracks)
        tempos = tuple(track.tempo_and_key for track in self.tracks)
        tempo = _Column("Tempo and key", 4, tempos, mark=".tempo")
        lengths = tuple(map(self._length, self.tracks))
        length = _Column("Length", 1.4, lengths, align="right", mark=".timed")
        # The name takes the room of the tempo when no track has one.
        name = _Column("Track", 4 if tempo.is_filled else 8, titles, NAME)
        optional = [column for column in (tempo, length) if column.is_filled]
        return [_Column("#", 0.7, numbers), name, *optional]

    def _marks(self, columns: int) -> list[dict[str, object]]:
        """Return the styles that mark the current track's row.

        lux refuses a style for a row the table does not hold, which is what the
        current track's row is until the tracks have been read. A track that left the
        album has no cursor, and so no row.
        """
        cursor = self.view.now_playing
        if cursor is None or cursor.index > len(self.tracks):
            return []
        return [
            {"row_id": str(cursor.index), "column": column, **CURRENT_ROW}
            for column in range(columns)
        ]

    @staticmethod
    def _length(track: TrackDetails) -> str:
        """Return the track's length, blank when nobody could read it."""
        if track.duration_ms is None:
            return ""
        return clock_time(round(track.duration_ms / 1000))
