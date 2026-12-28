"""Tests for ``PlayingTab``, the part of the scene that lists what plays."""

from __future__ import annotations

from typing import cast

from punt_lux.wire.model.elements.table import TableElement

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.scene import PlayingTab
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

_ONE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_SEVERAL = PlayingSource("radio", "Several albums", None)


def _view(source: PlayingSource, index: int, of: int) -> PlayerView:
    return PlayerView(PlayerMode.PLAYING, source, NowPlaying(index=index, of=of))


def _parts(*lengths: int | None) -> tuple[PartEntry, ...]:
    return tuple(
        PartEntry(
            index=n, file=f"{n:03d}.mp3", status=PartStatus.READY, duration_ms=length
        )
        for n, length in enumerate(lengths, 1)
    )


def _table(index: int, parts: tuple[PartEntry, ...]) -> dict[str, object]:
    (table,) = PlayingTab(_view(_ONE, index, max(1, len(parts))), parts).children()
    return table


def _marked_rows(table: dict[str, object]) -> set[object]:
    styles = cast("list[dict[str, object]]", table["cell_styles"])
    return {style["row_id"] for style in styles}


def test_the_parts_are_listed_in_order_and_the_current_one_is_marked() -> None:
    table = _table(2, _parts(None, None, None))

    assert table["columns"] == ["#", "File"]
    assert table["rows"] == [[1, "001.mp3"], [2, "002.mp3"], [3, "003.mp3"]]
    assert _marked_rows(table) == {"2"}


def test_lengths_have_a_column_when_a_part_records_one() -> None:
    table = _table(1, _parts(59_600, 3_725_000, None))

    assert table["columns"] == ["#", "File", "Length"]
    rows = cast("list[list[object]]", table["rows"])
    assert [row[2] for row in rows] == ["1:00", "1:02:05", ""]


def test_a_table_with_lengths_is_another_table_to_lux() -> None:
    assert _table(1, _parts(None))["id"] != _table(1, _parts(1000))["id"]


def test_no_row_is_marked_until_the_current_part_is_listed() -> None:
    (table,) = PlayingTab(_view(_ONE, 3, 3), ()).children()
    assert table["rows"] == []
    assert table["cell_styles"] == []


def test_lux_accepts_the_table() -> None:
    table = TableElement.from_dict(_table(2, _parts(1000, None)))
    assert table.id == "music.playing.timed"


def test_a_click_on_a_part_sends_nothing() -> None:
    table = _table(1, _parts(None))
    assert "handlers" not in table
    assert table.get("selection_mode", "none") == "none"


def test_finding_7_several_albums_list_no_parts_and_mark_no_row() -> None:
    (line,) = PlayingTab(_view(_SEVERAL, 5, 36), ()).children()
    assert line["kind"] == "text"
    assert line["content"] == "Playing the tracks of several albums."
