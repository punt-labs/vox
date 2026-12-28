"""Tests for AlbumListScene: the element tree the Music window is drawn from.

Elements are found by id, never by position. The two lines at the top, the
transport controls, the warning line and the album table are there in every state,
so a playback transition is a patch and moves nothing.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from punt_lux.wire.model.elements.image import ImageElement

from punt_vox.core.lux_common import LiveScene
from punt_vox.core.lux_common.scene_push import PatchScene
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.daemon.music_player.one_line import STATUS_ROOM, OneLine
from punt_vox.daemon.music_player.parts_store import PartsState
from punt_vox.daemon.music_player.playback_notice import PlaybackNotice
from punt_vox.daemon.music_player.player_view import PlayerView
from punt_vox.daemon.music_player.scene import AlbumListScene, PlayingTab
from punt_vox.daemon.programs.track_details import TrackDetails

from . import design

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from punt_lux.wire.operations import RenderRequest

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]


def _scene(
    albums: tuple[Album, ...],
    view: PlayerView,
    notice: PlaybackNotice | None = None,
) -> AlbumListScene:
    """Build the scene the way the player does: with the playing album's tracks."""
    parts = next((a.read().parts for a in albums if a.id == view.album), ())
    tracks = tuple(TrackDetails(f"Song {part.index}") for part in parts)
    return AlbumListScene(
        albums, view, tracks, notice=notice or PlaybackNotice.silent()
    )


def _by_id(elements: list[dict[str, object]], elem_id: str) -> dict[str, object]:
    """Return the scene element with ``elem_id`` (the scene is a flat id-keyed list)."""
    # A table is a child of its tab.
    tabs = cast(
        "list[dict[str, list[dict[str, object]]]]",
        next((e["tabs"] for e in elements if e["id"] == "music.tabs"), []),
    )
    inside = [child for tab in tabs for child in tab["children"]]
    return next(e for e in [*elements, *inside] if e["id"] == elem_id)


def _tab_ids(scene: AlbumListScene) -> list[object]:
    """Return the ids of the tabs the scene has, left to right."""
    bar = _by_id(scene.render_request(design.ENLARGED).elements, "music.tabs")
    return [tab["id"] for tab in cast("list[dict[str, object]]", bar["tabs"])]


def _table(elements: list[dict[str, object]]) -> dict[str, object]:
    """Return the album table -- a top-level element now, not nested under a header."""
    return _by_id(elements, "music.albums")


def _paused(status: ProgramStatus) -> ProgramStatus:
    """Return a copy of a playing status suspended in place (transport pause)."""
    return replace(status, paused=True)


def test_scene_region_order_when_idle(album_of: AlbumFactory) -> None:
    # The idle roster is the active roster: same ids, same order, same count. That
    # is what lets pressing play refresh the widget instead of re-installing it.
    request = _scene((album_of("aa11bb"),), PlayerView.idle()).render_request(
        design.ENLARGED
    )

    assert request.scene_id == "vox.music"
    assert request.title == "Music"
    # No "music.header": the lux frame is already titled "Music".
    assert [element["id"] for element in request.elements] == [
        "music.now.album",
        "music.now.position",
        "music.progress",
        "music.transport",
        "music.tabs",
        "music.status",
    ]


def test_now_playing_block_shows_track_album_and_position(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb", name="Techno Mix")
    view = PlayerView.idle().following(playing_of(album, 1, 3), (album,))

    elements = _scene((album,), view).render_request(design.ENLARGED).elements

    title = _by_id(elements, "music.now.album")
    assert (title["kind"], title["content"]) == ("markdown", "### Song 1")
    assert _by_id(elements, "music.now.position") == {
        "kind": "text",
        "id": "music.now.position",
        "content": "Techno Mix  \N{MIDDLE DOT}  1 of 3",
        "style": "caption",
        "tooltip": "",
    }


def test_now_playing_name_is_the_playing_twins_own_row_name(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # Two albums sharing a title are told apart by id in the table; the window
    # must carry the playing one's row name, not the bare title both share.
    first = album_of("aa11bb", name="Techno Mix")
    second = album_of("cc22dd", name="Techno Mix")
    view = PlayerView.idle().following(playing_of(second, 1, 3), (first, second))

    elements = _scene((first, second), view).render_request(design.ENLARGED).elements

    line = _by_id(elements, "music.now.position")["content"]
    assert line == "Techno Mix (cc22dd)  \N{MIDDLE DOT}  1 of 3"


def test_now_playing_album_name_is_markdown_escaped(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # The album name is agent/user-influenced. A name carrying markdown
    # metacharacters must render inert under the heading: the ``### `` marker
    # keeps its prominence, the name injects no heading, emphasis, or link.
    album = album_of("aa11bb", name="Pwn *x* #h [a](b)")
    view = PlayerView.idle().following(playing_of(album, 1, 3), (album,))

    elements = AlbumListScene((album,), view).render_request(design.ENLARGED).elements

    content = _by_id(elements, "music.now.album")["content"]
    assert content == "### Pwn \\*x\\* \\#h \\[a\\]\\(b\\)"
    # The only unescaped ``#`` is the heading marker itself -- the name's own
    # ``#`` is backslash-escaped, so no second heading is forged.
    assert isinstance(content, str)
    assert "\\#h" in content  # the name's # is escaped, not a heading


def _controls(elements: list[dict[str, object]]) -> list[object]:
    """Return the transport controls a click works on."""
    regions = _by_id(elements, "music.transport")["regions"]
    assert isinstance(regions, list)
    return [region["id"] for region in regions]


def test_playing_and_paused_offer_opposite_controls(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb", name="Techno Mix")
    status = playing_of(album, 1, 3)
    playing = _scene((album,), PlayerView.idle().following(status, (album,)))
    paused = _scene((album,), PlayerView.idle().following(_paused(status), (album,)))

    assert "pause" in _controls(playing.render_request(design.ENLARGED).elements)
    assert "resume" in _controls(paused.render_request(design.ENLARGED).elements)


@pytest.mark.parametrize(
    ("count", "line"),
    [
        (0, "No albums yet. Ask for some music to make the first one."),
        (1, "1 album"),
        (28, "28 albums"),
    ],
)
def test_idle_invites_a_choice_and_counts_the_albums(
    album_of: AlbumFactory, count: int, line: str
) -> None:
    albums = tuple(album_of(f"aa{i:04x}", name=f"Album {i}") for i in range(count))
    elements = (
        _scene(albums, PlayerView.idle()).render_request(design.ENLARGED).elements
    )

    assert _by_id(elements, "music.now.album")["content"] == "### Choose your vibe"
    assert _by_id(elements, "music.now.position")["content"] == line
    assert _controls(elements) == []


def test_starting_and_stopping_moves_no_control(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # Above the controls are one line of title and one of text in every state, and
    # the controls' drawing has one size; the warning line is below the tabs.
    album = album_of("aa11bb", name="A name that goes on and on " * 5)
    playing = PlayerView.idle().following(playing_of(album, 1, 3), (album,))
    for view in (PlayerView.idle(), playing):
        elements = _scene((album,), view).render_request(design.ENLARGED).elements
        assert [e["id"] for e in elements[:4]] == [
            "music.now.album",
            "music.now.position",
            "music.progress",
            "music.transport",
        ]
        title = _by_id(elements, "music.now.album")["content"]
        assert isinstance(title, str)
        assert OneLine(title.removeprefix("### ")).width <= 2940


def test_album_table_columns_key_column_and_play_publish(
    album_of: AlbumFactory,
) -> None:
    albums = (album_of("aa11bb", name="Techno Mix"), album_of("cc22dd", name="Ambient"))
    table = _table(
        _scene(albums, PlayerView.idle()).render_request(design.ENLARGED).elements
    )

    assert table["kind"] == "table"
    assert table["columns"] == ["Album", "Genre"]  # no id column
    assert table["key_column"] == 0  # the Album (name) column is the row-id source
    assert table["selection_mode"] == "single"
    # Selecting a row publishes music.play; the ``publish`` sugar key IS the decorator
    # declaration. lux delivers the clicked row's key cell (the album name) as
    # payload['anchor'], which voxd resolves back to an id.
    assert table["handlers"] == [
        {"event": "row_selection_changed", "publish": ["music.play"]}
    ]


def test_album_table_is_sortable_with_resizable_columns(
    album_of: AlbumFactory,
) -> None:
    # ``resizable`` lets the user drag a column border and ``sortable`` turns on the
    # Display-local column sort; the default borders/row-backgrounds ride alongside.
    table = _table(
        _scene((album_of("aa11bb"),), PlayerView.idle())
        .render_request(design.ENLARGED)
        .elements
    )
    assert table["flags"] == ["borders", "row_bg", "resizable", "sortable"]


def test_album_table_rows_carry_name_and_genre(
    album_of: AlbumFactory,
) -> None:
    album = album_of("aa11bb", name="Techno Mix", tracks=7)
    scene = _scene((album,), PlayerView.idle())
    table = _table(scene.render_request(design.ENLARGED).elements)

    ((name, genre),) = cast("list[list[str]]", table["rows"])
    assert (name.rstrip(), genre) == ("Techno Mix", "techno")


def test_album_table_leaves_the_playing_row_name_unmarked(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # A visible marker in the name cell would move the row in the sort order and
    # change the key a click sends. The row's colour marks it instead.
    first = album_of("aa11bb", name="Techno Mix")
    second = album_of("cc22dd", name="Ambient Drift")
    view = PlayerView.idle().following(playing_of(first, 2, 3), (first, second))

    table = _table(
        _scene((first, second), view).render_request(design.ENLARGED).elements
    )
    rows = table["rows"]
    assert isinstance(rows, list)

    assert [row[0].rstrip() for row in rows] == ["Techno Mix", "Ambient Drift"]


def test_only_the_playing_albums_row_is_coloured(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    first = album_of("aa11bb", name="Techno Mix")
    second = album_of("cc22dd", name="Ambient Drift")
    view = PlayerView.idle().following(playing_of(second, 2, 3), (first, second))

    playing = _table(
        _scene((first, second), view).render_request(design.ENLARGED).elements
    )
    idle = _table(
        _scene((first, second), PlayerView.idle())
        .render_request(design.ENLARGED)
        .elements
    )

    styles = cast("list[dict[str, object]]", playing["cell_styles"])
    assert {str(style["row_id"]).rstrip() for style in styles} == {"Ambient Drift"}
    assert idle["cell_styles"] == []


def test_unnamed_album_row_titles_as_album(album_of: AlbumFactory) -> None:
    table = _table(
        _scene((album_of("aa11bb", name=None),), PlayerView.idle())
        .render_request(design.ENLARGED)
        .elements
    )
    rows = table["rows"]
    assert isinstance(rows, list)
    assert (
        rows[0][0].rstrip() == "Album"
    )  # sole unnamed album titles cleanly as "Album"


def test_warning_notice_renders_the_status_line(album_of: AlbumFactory) -> None:
    # A failure notice the receive leg raised shows as the one-line status surface, so
    # a click that could not be applied is visible in the scene, not only the log.
    album = album_of("aa11bb", name="Techno Mix")
    warning = "⚠ couldn't play Techno Mix — it has no tracks yet"
    scene = _scene((album,), PlayerView.idle(), PlaybackNotice.warning(warning))

    assert _by_id(scene.render_request(design.ENLARGED).elements, "music.status") == {
        "kind": "text",
        "id": "music.status",
        "content": warning,
        "tooltip": "",
        "elide": True,
    }


def test_a_long_fault_stays_on_one_line_with_all_of_it_in_the_tooltip(
    album_of: AlbumFactory,
) -> None:
    view = replace(PlayerView.idle(), trouble=f"stopped: {'mpv said no; ' * 12}")
    elements = (
        _scene((album_of("aa11bb"),), view).render_request(design.ENLARGED).elements
    )
    status = _by_id(elements, "music.status")

    shown = str(status["content"])
    assert OneLine(shown).width <= STATUS_ROOM
    assert shown.startswith("⚠ stopped: mpv said no;")
    assert shown.endswith("…")
    assert status["tooltip"] == OneLine(f"⚠ {view.trouble}").text
    assert status["elide"] is True  # Lux keeps it on one line at any size


def test_silent_notice_leaves_the_status_line_empty(album_of: AlbumFactory) -> None:
    # The default silent notice keeps the slot present but empty -- the same scene
    # shape as a warning, so a later silent re-push clears a prior warning in place.
    scene = _scene((album_of("aa11bb"),), PlayerView.idle())

    assert (
        _by_id(scene.render_request(design.ENLARGED).elements, "music.status")[
            "content"
        ]
        == ""
    )


class TestSuccessiveRendersArePatchable:
    """What two real vox.music renders ask the differ for, transition by transition.

    These are the properties the reported bug turns on: every playback transition
    has to be expressible as a field patch, or the push falls back to a full
    install and the frame comes forward on its own.
    """

    @staticmethod
    def _patched(
        before: RenderRequest, after: RenderRequest
    ) -> dict[str, Mapping[str, object]]:
        """Return the patch the differ emits for ``before`` -> ``after``, by id."""
        live = LiveScene()
        live.install(before)
        push = live.plan(after)
        assert isinstance(push, PatchScene)
        return {patch.element_id: patch.fields for patch in push.patches.patches}

    def test_finding_14_a_track_change_is_a_patch_and_names_no_tab(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        # Mid-pool, so no control changes with it: the two lines and the marked row
        # are the whole widget's answer to advancing a track.
        album = album_of("aa11bb", name="Techno Mix", tracks=12)
        second = _scene(
            (album,), PlayerView.idle().following(playing_of(album, 2, 12), (album,))
        )
        third = _scene(
            (album,), PlayerView.idle().following(playing_of(album, 3, 12), (album,))
        )

        patched = self._patched(
            second.render_request(design.ENLARGED),
            third.render_request(design.ENLARGED),
        )

        assert patched["music.now.position"] == {
            "content": "Techno Mix  \N{MIDDLE DOT}  3 of 12"
        }
        assert patched["music.now.album"]["content"] == "### Song 3"
        assert set(patched["music.playing"]) == {"cell_styles"}
        assert set(patched) == {
            "music.now.album",
            "music.now.position",
            "music.playing",
        }

    def test_reaching_the_last_track_also_disables_next(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        album = album_of("aa11bb", name="Techno Mix", tracks=12)
        before = _scene(
            (album,), PlayerView.idle().following(playing_of(album, 11, 12), (album,))
        )
        last = _scene(
            (album,), PlayerView.idle().following(playing_of(album, 12, 12), (album,))
        )

        patched = self._patched(
            before.render_request(design.ENLARGED), last.render_request(design.ENLARGED)
        )

        assert set(patched["music.transport"]) == {"commands", "regions"}

    def test_finding_5_the_playing_tab_comes_and_goes_with_playback(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        album = album_of("aa11bb", name="Techno Mix", tracks=12)
        status = playing_of(album, 1, 12)
        idle = _scene((album,), PlayerView.idle())
        playing = _scene((album,), PlayerView.idle().following(status, (album,)))
        paused = _scene(
            (album,), PlayerView.idle().following(_paused(status), (album,))
        )

        assert _tab_ids(idle) == ["music"]
        assert _tab_ids(playing) == ["music", "playing"]  # rightmost
        assert _tab_ids(paused) == ["music", "playing"]

    def test_finding_7_several_albums_have_the_playing_tab_too(
        self, album_of: AlbumFactory, radio_of: Callable[[int, int], ProgramStatus]
    ) -> None:
        album = album_of("aa11bb")
        view = PlayerView.idle().following(radio_of(5, 36), (album,))

        scene = _scene((album,), view)

        elements = scene.render_request(design.ENLARGED).elements
        assert _tab_ids(scene) == ["music", "playing"]
        assert _by_id(elements, "music.now.album")["content"] == "### Several albums"
        regions = _by_id(elements, "music.transport")["regions"]
        assert isinstance(regions, list)
        assert [r["id"] for r in regions] == ["prev", "pause", "next"]

    def test_play_to_pause_patches_only_the_controls(
        self, album_of: AlbumFactory, playing_of: PlayingFactory
    ) -> None:
        album = album_of("aa11bb", name="Techno Mix", tracks=12)
        status = playing_of(album, 1, 12)
        playing = _scene((album,), PlayerView.idle().following(status, (album,)))
        paused = _scene(
            (album,), PlayerView.idle().following(_paused(status), (album,))
        )

        patched = self._patched(
            playing.render_request(design.ENLARGED),
            paused.render_request(design.ENLARGED),
        )

        assert {name: set(fields) for name, fields in patched.items()} == {
            "music.transport": {"commands", "regions"}
        }


def test_the_frame_floats_above_the_tiles(album_of: AlbumFactory) -> None:
    request = _scene((album_of("aa11bb"),), PlayerView.idle()).render_request(
        design.ENLARGED
    )
    assert request.frame is not None
    assert request.frame.flags is not None
    assert request.frame.flags.floating


def test_the_window_opens_with_room_for_a_cover_and_twelve_tracks(
    album_of: AlbumFactory,
) -> None:
    request = _scene((album_of("aa11bb"),), PlayerView.idle()).render_request(
        design.ENLARGED
    )
    assert request.frame is not None
    assert request.frame.size == (688, 978)


def test_the_frame_id_is_the_frame_the_scene_lands_in(
    album_of: AlbumFactory,
) -> None:
    # The menu entry names this frame so the display can reopen it; if the scene
    # were ever pushed into a differently-named frame, the entry would reopen
    # nothing.
    request = _scene((album_of("aa11bb"),), PlayerView.idle()).render_request(
        design.ENLARGED
    )
    named = request.frame.frame_id if request.frame is not None else None
    assert (named or request.scene_id) == AlbumListScene.FRAME_ID


def _times(scene: AlbumListScene) -> list[tuple[object, object]]:
    """Return the two times beside the bar, each with its color."""
    bar = _by_id(scene.render_request(design.ENLARGED).elements, "music.progress")
    return [(c["text"], c["color"]) for c in design.commands(bar) if c["cmd"] == "text"]


def test_a_track_whose_position_is_not_read_yet_shows_its_length(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # Between two tracks mpv has no file for a moment, and so no position.
    album = album_of("aa11bb")
    view = PlayerView.idle().following(playing_of(album, 1, 1), (album,))
    tracks = (TrackDetails("Dreamwave", duration_ms=195_000),)

    assert view.position is None
    assert _times(AlbumListScene((album,), view, tracks)) == [
        ("0:00", "#9A9A9A"),
        ("3:15", "#9A9A9A"),
    ]
    # With mpv broken nobody knows how far the track is, and the times stay dim.
    broken = replace(view, trouble="mpv stopped")
    assert _times(AlbumListScene((album,), broken, tracks)) == [("0:00", "#4A4A4A")] * 2


def _with_cover(view: PlayerView, cover: Path) -> PlayerView:
    """Return ``view`` with a cover for what plays."""
    assert view.source is not None
    return replace(view, source=replace(view.source, cover=cover))


def test_a_cover_stands_left_of_the_title_and_the_controls(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    view = PlayerView.idle().following(playing_of(album, 2, 3), (album,))
    covered = _with_cover(view, Path("/covers/night-drive.png"))

    elements = _scene((album,), covered).render_request(design.ENLARGED).elements

    header = _by_id(elements, "music.header")
    cover, beside = cast("list[dict[str, object]]", header["children"])
    texts = cast("list[dict[str, object]]", beside["children"])
    assert (header["layout"], beside["layout"]) == ("columns", "rows")
    assert (cover["kind"], cover["path"]) == ("image", "/covers/night-drive.png")
    assert (cover["width"], cover["height"]) == (300, 300)
    assert [e["id"] for e in texts] == [
        "music.now.album",
        "music.now.position",
        "music.progress",
        "music.transport",
    ]
    assert [e["id"] for e in elements][1:] == ["music.tabs", "music.status"]


@pytest.mark.parametrize("covered", [False, True])
def test_a_title_in_wide_letters_is_cut_to_one_line(
    album_of: AlbumFactory, playing_of: PlayingFactory, *, covered: bool
) -> None:
    # A title on two lines pushes the controls down.
    name = "Wwwwwwwwww Mmmmmmmmmm Wwwwwwwwww Mmmmmmmmmm Wwwwwwwwww"
    album = album_of("aa11bb", name=name)
    view = PlayerView.idle().following(playing_of(album, 1, 3), (album,))
    view = _with_cover(view, Path("/covers/a.png")) if covered else view

    tracks = (TrackDetails(name),)
    elements = (
        AlbumListScene((album,), view, tracks).render_request(design.ENLARGED).elements
    )
    if covered:
        _, beside = cast("list[dict[str, object]]", elements[0]["children"])
        elements = cast("list[dict[str, object]]", beside["children"])
    title = str(_by_id(elements, "music.now.album")["content"]).removeprefix("### ")

    # The widths, in hundredths of the letter size, that one line had on the screen.
    assert OneLine(title).width <= (1390 if covered else 2940)
    assert title.startswith("Wwwwwwwwww Mmm")


def test_without_a_cover_there_is_no_empty_square(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    view = PlayerView.idle().following(playing_of(album, 2, 3), (album,))

    for shown in (view, PlayerView.idle()):
        elements = _scene((album,), shown).render_request(design.ENLARGED).elements
        assert "music.header" not in {e["id"] for e in elements}
        assert "image" not in {str(e["kind"]) for e in elements}


def test_a_cover_leaves_with_the_album_it_belongs_to(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    first, second = album_of("aa11bb", name="One"), album_of("cc22dd", name="Two")
    albums = (first, second)
    view = PlayerView.idle().following(playing_of(first, 1, 3), albums)
    covered = _with_cover(view, Path("/covers/one.png"))

    other = covered.following(playing_of(second, 1, 3), albums)
    stopped = covered.following(ProgramStatus.idle(), albums)

    assert [view.cover for view in (covered, other, stopped)] == [
        Path("/covers/one.png"),
        None,
        None,
    ]


def test_lux_accepts_the_scene_with_a_cover(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    view = PlayerView.idle().following(playing_of(album, 2, 3), (album,))
    covered = _with_cover(view, Path("/covers/night-drive.png"))
    header = _by_id(
        _scene((album,), covered).render_request(design.ENLARGED).elements,
        "music.header",
    )
    cover = cast("list[dict[str, object]]", header["children"])[0]

    assert ImageElement.from_dict(cover).validate() == ()


@pytest.mark.parametrize("durations", [None, 200_000])
def test_the_columns_of_the_playing_table_can_be_resized(
    album_of: AlbumFactory, playing_of: PlayingFactory, durations: int | None
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    view = PlayerView.idle().following(playing_of(album, 1, 1), (album,))
    track = TrackDetails("Dreamwave", duration_ms=durations)
    (table,) = PlayingTab(view, (track,), PartsState.READ).children()
    assert "resizable" in cast("list[str]", table["flags"])


def test_every_table_leaves_a_line_free_for_the_warning(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # The warning is under the tabs. A table that took all the height would push it
    # out of the window and give the window a second scroll bar.
    album = album_of("aa11bb", name="Night Drive")
    view = PlayerView.idle().following(playing_of(album, 2, 3), (album,))
    elements = _scene((album,), view).render_request(design.ENLARGED).elements

    tables = [_by_id(elements, name) for name in ("music.albums", "music.playing")]
    assert [table["scroll_reserve_lines"] for table in tables] == [1, 1]


def test_names_are_brighter_than_what_goes_with_them(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    view = PlayerView.idle().following(playing_of(album, 2, 3), (album,))
    elements = _scene((album,), view).render_request(design.ENLARGED).elements

    albums, parts = (_by_id(elements, i) for i in ("music.albums", "music.playing"))
    assert albums["column_colors"] == ["#B4B4B4", "#9A9A9A"]
    assert parts["column_colors"] == ["#9A9A9A", "#B4B4B4"]


@pytest.mark.parametrize("paused", [False, True])
def test_a_track_that_left_its_album_is_still_what_plays(
    album_of: AlbumFactory, playing_of: PlayingFactory, *, paused: bool
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    status = replace(
        playing_of(album, 2, 3), now_playing=None, unlisted=True, paused=paused
    )
    scene = _scene((album,), PlayerView.idle().following(status, (album,)))
    elements = scene.render_request(design.ENLARGED).elements

    assert _tab_ids(scene) == ["music", "playing"]
    assert _by_id(elements, "music.now.album")["content"] == "### Night Drive"
    position = _by_id(elements, "music.now.position")["content"]
    assert position == "A track no longer in the album"
    assert _controls(elements) == ["prev", "resume" if paused else "pause", "next"]


def test_a_track_that_left_its_album_marks_no_row(
    album_of: AlbumFactory, playing_of: PlayingFactory
) -> None:
    # The row its old position names is another track's by now.
    album = album_of("aa11bb", name="Night Drive")
    status = playing_of(album, 2, 3)
    view = PlayerView.idle().following(status, (album,))
    left = replace(status, now_playing=None, unlisted=True)
    gone = view.following(left, (album,))
    elements = _scene((album,), gone).render_request(design.ENLARGED).elements

    position = _by_id(elements, "music.now.position")["content"]
    assert position == "A track no longer in the album"
    assert _by_id(elements, "music.playing")["cell_styles"] == []
