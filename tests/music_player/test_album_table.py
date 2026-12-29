"""Tests for ``AlbumTable``: the row keys, the coloured row and what lux decodes."""

from __future__ import annotations

import runpy
from importlib.resources import files
from typing import TYPE_CHECKING, Protocol, cast

import pytest
from punt_lux.wire.model.elements.table import TableElement

from punt_vox.daemon.music_player.album_names import AlbumNames
from punt_vox.daemon.music_player.album_table import AlbumTable
from punt_vox.daemon.programs.album_id import AlbumId

from .lux_text import shown

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]


type _Row = tuple[str, tuple[object, ...]]


class _Sort(Protocol):
    def order(
        self, pairs: list[_Row], specs: tuple[tuple[int, bool], ...]
    ) -> list[_Row]: ...


def _lux_sort() -> _Sort:
    """Return Lux's own table sort.

    It is run from its file: importing its package needs the display's graphics
    library, which vox does not install.
    """
    sort = files("punt_lux") / "display" / "renderers" / "imgui" / "table_sort.py"
    module = runpy.run_path(str(sort))
    return cast("Callable[[], _Sort]", module["TableSort"])()


def _elements(
    albums: tuple[Album, ...], playing: AlbumId | None = None
) -> dict[str, object]:
    return AlbumTable(albums, playing).to_dict()


def _coloured(table: dict[str, object]) -> set[object]:
    """Return the keys of the rows the table colours."""
    styles = cast("list[dict[str, object]]", table["cell_styles"])
    return {style["row_id"] for style in styles}


def _keys(table: dict[str, object]) -> list[str]:
    """Return every row's key, top to bottom."""
    return [str(row[0]) for row in cast("list[list[object]]", table["rows"])]


def test_the_playing_albums_row_is_coloured_and_no_other(
    album_of: AlbumFactory,
) -> None:
    playing = album_of("cc22dd", name="Ambient Drift")
    table = _elements((album_of("aa11bb", name="Techno Mix"), playing), playing.id)
    assert _coloured(table) == {_keys(table)[1]}


def test_no_row_is_coloured_when_no_one_album_plays(album_of: AlbumFactory) -> None:
    albums = (album_of("aa11bb", name="Techno Mix"),)
    assert _coloured(_elements(albums)) == set()
    assert _coloured(_elements(albums, AlbumId("ffffff"))) == set()  # just deleted


def test_no_row_is_ever_selected(album_of: AlbumFactory) -> None:
    """Lux says nothing about a click on a row that is selected already."""
    album = album_of("aa11bb", name="Techno Mix")
    assert _elements((album,), album.id)["selected_row_ids"] == []


def test_finding_3_every_click_gives_the_rows_keys_never_used_before(
    album_of: AlbumFactory,
) -> None:
    # Lux holds a clicked row selected by its key, and says nothing about another
    # click on it. A key that came back would find its old row still held.
    album = album_of("aa11bb", name="Techno Mix")
    keys = [
        _keys(AlbumTable((album,), album.id, clicks).to_dict())[0]
        for clicks in range(200)
    ]
    assert len(set(keys)) == len(keys)


def test_the_keys_look_like_the_albums_names_and_resolve_to_the_albums(
    album_of: AlbumFactory,
) -> None:
    albums = (
        album_of("aa11bb", name="Techno Mix"),
        album_of("cc22dd", name="Techno Mix"),
    )
    names = AlbumNames(albums)
    for clicks in (0, 1, 2, 37):
        keys = _keys(AlbumTable(albums, None, clicks).to_dict())
        assert [shown(key) for key in keys] == [names.friendly(a) for a in albums]
        assert [names.resolve(key).id for key in keys] == [a.id for a in albums]


@pytest.mark.parametrize("clicks", [0, 1, 2, 5, 0b101101, 2**24 - 1])
def test_lux_sorts_the_rows_as_the_albums_names_sort(
    album_of: AlbumFactory, clicks: int
) -> None:
    names = ["Night", "Night Drive", "Night (Live)", "Nightfall", "Nïght", "A", "A B"]
    albums = tuple(
        album_of(f"aa11b{n}", name=name) for n, name in enumerate(reversed(names))
    )
    keys = _keys(AlbumTable(albums, None, clicks).to_dict())

    rows = _lux_sort().order([(key, (key,)) for key in keys], ((0, True),))

    assert [shown(key) for key, _ in rows] == sorted(names)


def test_what_names_a_row_follows_the_rows_in_the_wire_dict(
    album_of: AlbumFactory,
) -> None:
    # On a patch lux sets the fields in this order, and a style or a selection that
    # names a row the table does not hold yet is refused or dropped.
    fields = list(_elements((album_of("aa11bb", name="Techno Mix"),)))
    assert fields.index("rows") < fields.index("cell_styles")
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
