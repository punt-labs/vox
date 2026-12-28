"""Tests for AlbumTable: the click-to-play grid, and its selection.

The scene reaches AlbumTable only with a catalogued playing id (PlayerView's T7
guarantee), so these tests drive it directly to pin the two edges the scene cannot
reach: a playing id absent from the table's own albums selects no row, and the
selection names the playing album's friendly key cell.

``selected_row_ids`` is always emitted, empty list and all. That is not cosmetic:
a key present in one render and gone from the next is a shape change no patch can
express, so a vanishing selection would leave the stale row highlighted until
something forced a full re-install.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_lux.wire.model.elements.table import TableElement

from punt_vox.daemon.music_player.album_names import AlbumNames
from punt_vox.daemon.music_player.album_table import AlbumTable
from punt_vox.daemon.programs.album_id import AlbumId

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]


def _elements(
    albums: tuple[Album, ...], playing: AlbumId | None = None
) -> dict[str, object]:
    return AlbumTable(albums, playing).to_dict()


def test_no_playing_id_selects_no_row(album_of: AlbumFactory) -> None:
    assert _elements((album_of("aa11bb", name="Techno Mix"),))["selected_row_ids"] == []


def test_playing_id_selects_that_albums_key_cell(album_of: AlbumFactory) -> None:
    first = album_of("aa11bb", name="Techno Mix")
    second = album_of("cc22dd", name="Ambient Drift")

    table = _elements((first, second), second.id)

    assert table["selected_row_ids"] == ["Ambient Drift"]


def test_playing_id_absent_from_the_catalog_selects_no_row(
    album_of: AlbumFactory,
) -> None:
    # A playing id the table's own albums do not carry names no row -- the selection
    # empties rather than pointing at a row that is not there.
    albums = (album_of("aa11bb", name="Techno Mix"),)

    assert _elements(albums, AlbumId("ffffff"))["selected_row_ids"] == []


def test_rows_precede_the_selection_in_the_wire_dict(album_of: AlbumFactory) -> None:
    # lux's setters run in this order on a patch, and the selection is intersected
    # against the rows as they stand at setter time -- selection first would drop
    # every id the old row set lacked.
    table = _elements((album_of("aa11bb", name="Techno Mix"),))
    fields = list(table)

    assert fields.index("rows") < fields.index("selected_row_ids")


def _lux_table(albums: tuple[Album, ...]) -> TableElement:
    """Return the table as lux decodes it.

    The publish handler is left out: lux's standalone decoder has no publish bus.
    """
    wire = _elements(albums)
    return TableElement.from_dict({k: v for k, v in wire.items() if k != "handlers"})


def test_lux_reads_the_table_as_resizable_and_sortable(album_of: AlbumFactory) -> None:
    flags = _lux_table((album_of("aa11bb"),)).flags

    assert (flags.resizable, flags.sortable) == (True, True)


def test_a_row_names_its_own_album_in_every_sort_order(album_of: AlbumFactory) -> None:
    # Lux sorts the displayed rows but reports a click by the row's key cell, so
    # each row must resolve to its own album wherever the sort puts it -- twins
    # that share a title included.
    albums = (
        album_of("aa11bb", name="Techno Mix"),
        album_of("cc22dd", name="Ambient Drift"),
        album_of("ee33ff", name="Techno Mix"),
    )
    table = _lux_table(albums)
    by_name = sorted(table.rows, key=lambda row: str(row[0]))
    names = AlbumNames(albums)

    clicked = [names.resolve(table.row_id(row)).id.value for row in by_name]

    assert clicked == ["cc22dd", "aa11bb", "ee33ff"]
