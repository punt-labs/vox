"""Tests for the ``SelectionPlayback`` consume-only replay source.

Asserts the order (album by album, then the end, or from the start again on repeat),
that a track finished mid-play is picked up at the next pick, and that an empty
Selection is a caught boundary.
"""

from __future__ import annotations

from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.playback_source import PlaybackSource
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.status_sources import Place

from .conftest import GrowingShelf


def _union() -> Selection:
    return Selection.from_albums(
        [
            ("album-a", (Part("001.mp3", 1), Part("002.mp3", 2))),
            ("album-b", (Part("001.mp3", 1), Part("002.mp3", 2))),
        ]
    )


def _on_repeat() -> PlaybackSettings:
    return PlaybackSettings(repeat=True)


class TestConstruction:
    def test_begins_at_first_track(self) -> None:
        selection = _union()
        source = SelectionPlayback(selection)
        assert source.playing == selection.playable_pool()[0]

    def test_conforms_to_playback_source(self) -> None:
        source = SelectionPlayback(_union())
        assert isinstance(source, PlaybackSource)


class TestRotate:
    def test_on_repeat_it_goes_round_the_albums_in_order(self) -> None:
        source = SelectionPlayback(_union(), settings=_on_repeat)
        heard = [source.playing]
        for _ in range(4):
            source.rotate()
            heard.append(source.playing)
        assert [part.identity for part in heard if part] == [
            "album-a/001.mp3",
            "album-a/002.mp3",
            "album-b/001.mp3",
            "album-b/002.mp3",
            "album-a/001.mp3",
        ]

    def test_the_last_part_ends_the_program(self) -> None:
        source = SelectionPlayback(_single_album())
        assert [source.rotate() for _ in range(3)] == [True, True, False]

    def test_an_emptied_album_is_not_a_program_played_to_its_end(self) -> None:
        source = SelectionPlayback(Selection.from_albums([]))
        assert source.rotate()

    def test_the_last_part_ends_the_program_after_it_left_the_album(self) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1), Part("002.mp3", 2)])
        source = SelectionPlayback(Selection((shelf,)))
        source.rotate()
        del shelf.parts[1]
        assert source.rotate() is False

    def test_singleton_selection_replays_on_repeat(self) -> None:
        selection = Selection.from_albums([("album-a", (Part("001.mp3", 1),))])
        source = SelectionPlayback(selection, settings=_on_repeat)
        only = source.playing
        assert source.rotate()
        assert source.playing == only


class TestPosition:
    def test_position_begins_at_one(self) -> None:
        source = SelectionPlayback(_union())
        assert source.position == 1

    def test_position_agrees_with_the_scanned_index_across_rotations(self) -> None:
        selection = _union()
        source = SelectionPlayback(selection, settings=_on_repeat)
        pool = selection.playable_pool()
        for _ in range(20):
            source.rotate()
            playing = source.playing
            position = source.position
            assert playing is not None
            assert position is not None
            # The O(1) cursor matches the O(n) scan it replaces, and is 1-based.
            assert position == pool.index(playing) + 1
            assert 1 <= position <= len(pool)

    def test_position_is_none_when_empty(self) -> None:
        source = SelectionPlayback(Selection.from_albums([]))
        assert source.position is None


class TestReadsFinishedTracksAtEachPick:
    def test_a_track_finished_mid_play_is_picked_next(self) -> None:
        # Playback never hears of a creation: it reads the album at each pick,
        # so a track finished while the first plays is the next one picked.
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)))
        shelf.parts.append(Part("002.mp3", 2))
        source.rotate()
        assert source.playing == Part("album-a/002.mp3", 2)

    def test_an_empty_album_starts_with_nothing_playing(self) -> None:
        shelf = GrowingShelf("album-a", [])
        source = SelectionPlayback(Selection((shelf,)))
        assert source.playing is None

    def test_the_cue_holds_the_playing_part(self) -> None:
        source = SelectionPlayback(_union())
        assert source.cue is not None
        assert source.cue.part == source.playing

    def test_replaying_a_sole_part_is_a_new_cue(self) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)), settings=_on_repeat)
        before = source.cue
        source.rotate()
        assert source.cue is not before


class TestEmptyBoundary:
    def test_empty_selection_holds_no_cursor(self) -> None:
        source = SelectionPlayback(Selection.from_albums([]))
        assert source.playing is None
        assert source.cue is None

    def test_rotate_on_empty_is_a_no_op(self) -> None:
        source = SelectionPlayback(Selection.from_albums([]))
        source.rotate()
        assert source.playing is None

    def test_rotate_after_the_album_emptied_stops_the_cursor(self) -> None:
        # An album deleted outside ``remove`` empties the pool mid-play; the
        # stale part must not be replayed forever.
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)))
        shelf.parts.clear()
        source.rotate()
        assert source.playing is None

    def test_an_emptied_selection_has_no_cue(self) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)))
        shelf.parts.clear()
        source.rotate()
        assert source.cue is None

    def test_an_emptied_selection_says_why_it_stopped(self) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)))
        shelf.parts.clear()
        source.rotate()
        assert source.stopped_reason == "no finished tracks are left to play"


def _single_album() -> Selection:
    return Selection.from_albums(
        [("album-a", (Part("001.mp3", 1), Part("002.mp3", 2), Part("003.mp3", 3)))]
    )


class TestDeterministicStep:
    """The user's step: next does nothing at the end, previous restarts the first."""

    def test_step_forward_advances_by_one(self) -> None:
        source = SelectionPlayback(_single_album())
        assert source.position == 1
        source.step_forward()
        assert source.position == 2
        source.step_forward()
        assert source.position == 3

    def test_step_back_retreats_by_one(self) -> None:
        source = SelectionPlayback(_single_album())
        source.step_forward()
        source.step_forward()  # at part 3
        source.step_back()
        assert source.position == 2

    def test_next_at_the_last_part_is_a_no_op(self) -> None:
        source = SelectionPlayback(_single_album())
        source.step_forward()
        source.step_forward()  # at part 3 (the last)
        held = source.playing
        assert (source.has_next, source.step_forward()) == (False, False)
        assert source.position == 3
        assert source.playing == held

    def test_prev_at_the_first_part_starts_it_again(self) -> None:
        source = SelectionPlayback(_single_album())
        before = source.cue
        assert before is not None
        assert source.step_back() is True
        assert source.playing == before.part
        assert source.cue is not before

    def test_step_on_empty_is_a_no_op(self) -> None:
        source = SelectionPlayback(Selection.from_albums([]))
        source.step_forward()
        source.step_back()
        assert source.playing is None


class TestStepAfterAnAlbumOfSeveralWasDeleted:
    """The place of the album still says what comes before and after its parts."""

    @staticmethod
    def _orphaned() -> SelectionPlayback:
        """Return playback in the second of three albums, just emptied."""
        shelves = [
            GrowingShelf(name, [Part("001.mp3", 1), Part("002.mp3", 2)])
            for name in ("z-first", "a-second", "m-third")
        ]
        source = SelectionPlayback(Selection(tuple(shelves)))
        source.rotate()
        source.rotate()
        shelves[1].parts.clear()
        return source

    def test_next_is_the_first_part_of_the_album_after_it(self) -> None:
        source = self._orphaned()
        assert source.has_next
        assert source.step_forward()
        assert source.playing == Part("m-third/001.mp3", 1)

    def test_previous_is_the_last_part_of_the_album_before_it(self) -> None:
        source = self._orphaned()
        assert source.step_back()
        assert source.playing == Part("z-first/002.mp3", 2)


class TestStepAfterThePartLeftTheAlbum:
    """The playing part is no longer in the album, whose other parts are later."""

    @staticmethod
    def _orphaned(remaining: list[Part]) -> SelectionPlayback:
        """Return playback whose part 1 left an album that now holds *remaining*."""
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)))
        shelf.parts[:] = remaining
        return source

    def test_next_starts_the_first_part(self) -> None:
        source = self._orphaned([Part("002.mp3", 2), Part("003.mp3", 3)])
        assert source.step_forward() is True
        assert source.playing == Part("album-a/002.mp3", 2)

    def test_previous_starts_the_first_part(self) -> None:
        source = self._orphaned([Part("002.mp3", 2), Part("003.mp3", 3)])
        assert source.step_back() is True
        assert source.playing == Part("album-a/002.mp3", 2)

    def test_next_starts_the_only_part_left(self) -> None:
        source = self._orphaned([Part("002.mp3", 2)])
        assert source.step_forward() is True
        assert source.playing == Part("album-a/002.mp3", 2)

    def test_a_step_with_no_parts_left_does_nothing(self) -> None:
        source = self._orphaned([])
        cue = source.cue
        assert (source.step_forward(), source.step_back()) == (False, False)
        assert source.cue is cue


class _CountingShelf:
    """A shelf that counts how often playback reads it."""

    locator = "album"
    album = "album"
    fault: str | None = None
    reads = 0

    def ready_parts(self) -> tuple[Part, ...]:
        type(self).reads += 1
        return (Part("001.mp3", 1), Part("002.mp3", 2))


class TestPlace:
    def test_one_status_read_is_one_read_of_each_shelf(self) -> None:
        source = SelectionPlayback(Selection((_CountingShelf(),)))
        _CountingShelf.reads = 0
        place = source.place()
        assert (place, _CountingShelf.reads) == (Place(1, 2, has_next=True), 1)

    def test_a_loaded_track_gone_from_the_pool_has_no_number(self) -> None:
        # Part N of M must keep N <= M: a track the pool no longer holds has
        # no position, and asking must not fail.
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)))
        shelf.parts.clear()
        assert source.place() == Place(None, 0, has_next=False)

    def test_nothing_playing_has_no_number(self) -> None:
        source = SelectionPlayback(Selection(()))
        assert source.place() == Place(None, 0, has_next=False)
