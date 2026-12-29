"""Tests for ``PlayingTab``, the part of the scene that lists what plays."""

from __future__ import annotations

from typing import cast

import pytest
from punt_lux.wire.model.elements.table import TableElement

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.parts_store import PartsState
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.scene import PlayingTab
from punt_vox.daemon.music_player.wire import TrackRow
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.track_details import TrackDetails

from .lux_text import shown

_ONE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_SEVERAL = PlayingSource("radio", "Several albums", None)


def _view(source: PlayingSource, index: int, of: int) -> PlayerView:
    return PlayerView(PlayerMode.PLAYING, source, NowPlaying(index=index, of=of))


def _tracks(*lengths: int | None, tempo: str = "") -> tuple[TrackDetails, ...]:
    names = ("Outrun driver", "Dreamwave", "Darksynth")
    return tuple(
        TrackDetails(name, tempo, length)
        for name, length in zip(names, lengths, strict=False)
    )


def _table(index: int, tracks: tuple[TrackDetails, ...]) -> dict[str, object]:
    (table,) = PlayingTab(
        _view(_ONE, index, max(1, len(tracks))), tracks, PartsState.READ
    ).children()
    return table


def _marked_rows(table: dict[str, object]) -> set[object]:
    styles = cast("list[dict[str, object]]", table["cell_styles"])
    return {shown(style["row_id"]) for style in styles}


def _shown(table: dict[str, object]) -> list[list[object]]:
    """Return the rows as they look: the rest of a row's key cannot be seen."""
    rows = cast("list[list[object]]", table["rows"])
    return [[shown(row[0]), *row[1:]] for row in rows]


def test_the_parts_are_listed_in_order_and_the_current_one_is_marked() -> None:
    table = _table(2, _tracks(None, None, None))

    assert table["columns"] == ["#", "Track"]
    assert _shown(table) == [
        ["1", "Outrun driver"],
        ["2", "Dreamwave"],
        ["3", "Darksynth"],
    ]
    assert _marked_rows(table) == {"2"}


def test_lengths_have_a_column_when_a_part_records_one() -> None:
    table = _table(1, _tracks(59_600, 3_725_000, None))

    assert table["columns"] == ["#", "Track", "Length"]
    rows = cast("list[list[object]]", table["rows"])
    assert [row[2] for row in rows] == ["1:00", "1:02:05", ""]


def test_every_set_of_columns_is_another_table_to_lux() -> None:
    shapes = [
        _tracks(None),
        _tracks(1000),
        _tracks(None, tempo="100 BPM"),
        _tracks(1000, tempo="100 BPM"),
    ]
    assert len({str(_table(1, tracks)["id"]) for tracks in shapes}) == 4


@pytest.mark.parametrize(
    ("tempo", "length", "columns", "widths", "align"),
    [
        (
            "100 BPM, C major",
            195_000,
            ["#", "Track", "Tempo and key", "Length"],
            [0.7, 4, 4, 1.4],
            ["left", "left", "left", "right"],
        ),
        (
            "",
            195_000,
            ["#", "Track", "Length"],
            [0.7, 8, 1.4],
            ["left", "left", "right"],
        ),
        (
            "D Dorian",
            None,
            ["#", "Track", "Tempo and key"],
            [0.7, 4, 4],
            ["left", "left", "left"],
        ),
        ("", None, ["#", "Track"], [0.7, 8], ["left", "left"]),
    ],
)
def test_a_column_nobody_has_data_for_is_left_out(
    tempo: str,
    length: int | None,
    columns: list[str],
    widths: list[float],
    align: list[str],
) -> None:
    table = _table(1, _tracks(length, tempo=tempo))
    assert (table["columns"], table["column_widths"]) == (columns, widths)
    assert table["column_align"] == align


def test_the_tempo_and_key_stand_between_the_name_and_the_length() -> None:
    table = _table(1, _tracks(127_000, tempo="118 BPM, A minor"))
    assert _shown(table) == [["1", "Outrun driver", "118 BPM, A minor", "2:07"]]
    assert table["column_colors"] == ["#9A9A9A", "#B4B4B4", "#9A9A9A", "#9A9A9A"]


@pytest.mark.parametrize(
    ("state", "text"),
    [
        (PartsState.UNREAD, "Reading the tracks…"),
        (PartsState.READ, "No finished tracks"),
        (PartsState.UNREADABLE, "The tracks can't be read; trying again"),
        (PartsState.DELETED, "The album's files were deleted"),
    ],
)
def test_without_parts_the_one_row_says_why_and_is_not_marked(
    state: PartsState, text: str
) -> None:
    (table,) = PlayingTab(_view(_ONE, 1, 3), (), state).children()
    assert _shown(table) == [["", text]]
    assert table["cell_styles"] == []
    assert TableElement.from_dict(table).id == "music.playing"


@pytest.mark.parametrize("state", list(PartsState))
def test_parts_already_read_stay_listed_whatever_happened_since(
    state: PartsState,
) -> None:
    (table,) = PlayingTab(_view(_ONE, 1, 2), _tracks(None, None), state).children()
    assert _shown(table) == [["1", "Outrun driver"], ["2", "Dreamwave"]]


@pytest.mark.parametrize("tracks", [(), _tracks(1000, None)])
def test_lux_accepts_the_table(tracks: tuple[TrackDetails, ...]) -> None:
    wire = {k: v for k, v in _table(1, tracks).items() if k != "handlers"}
    assert TableElement.from_dict(wire).validate() == ()


@pytest.mark.parametrize(
    "file", ["002.mp3", "Kap Hoorn Süd.mp3", "a/b\r##%.mp3", "\udcff.mp3"]
)
def test_the_key_of_a_row_names_its_track(file: str) -> None:
    track = TrackDetails("Dreamwave", file=file)
    (table,) = PlayingTab(_view(_ONE, 1, 1), (track,), PartsState.READ, 5).children()
    ((key, _),) = cast("list[list[str]]", table["rows"])
    assert TrackRow.of_key(key) == TrackRow(AlbumId("aa11bb"), file)


def test_tracks_that_look_alike_have_keys_of_their_own() -> None:
    twins = tuple(TrackDetails("Dreamwave", file=f"{n}.mp3") for n in (1, 2))
    rows = cast("list[list[object]]", _table(1, twins)["rows"])
    assert rows[0][0] != rows[1][0]


def test_finding_7_several_albums_list_no_parts_and_mark_no_row() -> None:
    (line,) = PlayingTab(_view(_SEVERAL, 5, 36), (), PartsState.UNREAD).children()
    assert line["kind"] == "text"
    assert line["content"] == "Playing the tracks of several albums."
