"""``AlbumTable`` -- the click-to-play album grid of the scene.

One lux ``table`` of two sortable, resizable columns, **Album · Genre**, with one row
per catalogued album. The Album cell is the row's key. It shows the album's *friendly
name*, which is unique in the catalog (:class:`AlbumNames`), so voxd resolves a clicked
row back to one album. A visible marker in it would change the sort order.

**Click-to-play.** Lux publishes ``music.play`` with the row's key when a row becomes
selected, and says nothing about a click on a row that is selected already. It holds
the clicked row selected, by its key, even when told that no row is, because it takes
that for its own click not having come back yet. A click on the album that plays must
start it again, so after every click the keys change: each ends in blanks that spell
a count that goes up by one with each click and starts at a random number, so that
a new voxd does not repeat a key that lux still holds. The blanks cannot be seen and
leave the scroll position alone.

**Sort order.** Lux sorts by the whole key, blanks included. So a carriage return,
which draws nothing, ends the name. It sorts before every character a name holds, and
"Night" stays before "Night Drive" whatever blanks follow.

**Now-playing highlight.** The playing album's row is coloured instead, with cell
styles, which leave the sort order and the key alone. No row is coloured when
nothing plays or when several albums do.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final

from punt_vox.daemon.music_player.album_names import AlbumNames
from punt_vox.daemon.music_player.wire import MusicTopic

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album

__all__ = ["CURRENT_ROW", "DETAIL", "NAME", "STATUS_LINES", "AlbumTable"]

# How the row of what plays stands out, in every table of the window.
CURRENT_ROW: Final = {"color": "#FFFFFF", "bg": "#3A3A3A"}
# The other rows step back from it: names a little, what goes with a name more.
NAME: Final = "#B4B4B4"
DETAIL: Final = "#9A9A9A"
# The lines a table leaves free under it, where the window warns of a failed click.
STATUS_LINES: Final = 1
_TABLE_ID: Final = "music.albums"
_COLUMNS: Final = ("Album", "Genre")
# Two characters that both draw nothing, for the two digits.
_BLANKS: Final = str.maketrans({"0": " ", "1": "\N{NO-BREAK SPACE}"})
_NAME_END: Final = "\r"
_KEY_COLUMN: Final = 0  # the Album (name) column is the row-id source
_ROW_EVENT: Final = "row_selection_changed"
# Keep the default grid chrome (borders + row backgrounds), let the user drag a
# column border, and add the Display-local column sort; the wire form is the list
# of *enabled* flag names.
_FLAGS: Final = ["borders", "row_bg", "resizable", "sortable"]


@final
@dataclass(frozen=True, slots=True)
class AlbumTable:
    """Project the catalog onto the single-select, sortable album table.

    ``playing`` is the id of the one album that plays, ``None`` when there is none.
    ``clicks`` goes up with each row click, and no two counts give a row the same key.
    """

    albums: tuple[Album, ...]
    playing: AlbumId | None = None
    clicks: int = 0

    def to_dict(self) -> dict[str, object]:
        """Return the single-select, sortable album table wire dict, with the publish.

        A selection publishes ``music.play`` carrying the row's key cell as ``anchor``;
        voxd resolves that name to an album. The sort is local to the display.
        """
        names = AlbumNames(self.albums)
        return {
            "kind": "table",
            "id": _TABLE_ID,
            "columns": list(_COLUMNS),
            "rows": [
                [self._key(names.friendly(album)), album.manifest.tags.style]
                for album in self.albums
            ],
            "key_column": _KEY_COLUMN,
            "column_widths": [1, 1],
            "scroll_reserve_lines": STATUS_LINES,
            "column_colors": [NAME, DETAIL],
            "selection_mode": "single",
            "flags": list(_FLAGS),
            "handlers": [{"event": _ROW_EVENT, "publish": [MusicTopic.PLAY.value]}],
            # Styles and selection name rows, and on a patch lux sets the fields in
            # this order, so they follow the rows that they name.
            "cell_styles": self._highlight(names),
            "selected_row_ids": [],
        }

    def _highlight(self, names: AlbumNames) -> list[dict[str, object]]:
        """Return the styles that colour the playing album's row, if it has one."""
        playing = names.friendly_for_id(self.playing)
        if playing is None:
            return []
        return [
            {"row_id": self._key(playing), "column": column, **CURRENT_ROW}
            for column in range(len(_COLUMNS))
        ]

    def _key(self, name: str) -> str:
        """Return ``name``, its end, and the click count in binary as blanks."""
        return name + _NAME_END + f"{self.clicks:b}".translate(_BLANKS)
