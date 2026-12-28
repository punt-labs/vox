"""Tests for the ``SelectionPlayback`` consume-only replay source.

Asserts the modeled Radio invariants by name: ``playing in selection``, no
immediate repeat when ``#selection >= 2`` (reusing ``RotatePolicy``), a singleton
replays, a track finished mid-play is picked up at the next pick, and an empty
Selection is a caught boundary.
"""

from __future__ import annotations

from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.playback_source import PlaybackSource
from punt_vox.daemon.programs.rotate_policy import RotatePolicy
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback

from .conftest import AvoidRepeatPolicy, GrowingShelf


def _union() -> Selection:
    return Selection.from_albums(
        [
            ("album-a", (Part("001.mp3", 1), Part("002.mp3", 2))),
            ("album-b", (Part("001.mp3", 1), Part("002.mp3", 2))),
        ]
    )


class TestConstruction:
    def test_begins_at_first_track(self) -> None:
        selection = _union()
        source = SelectionPlayback(selection, RotatePolicy())
        assert source.playing == selection.playable_pool()[0]

    def test_conforms_to_playback_source(self) -> None:
        source = SelectionPlayback(_union(), RotatePolicy())
        assert isinstance(source, PlaybackSource)


class TestRotate:
    def test_playing_stays_in_selection(self) -> None:
        selection = _union()
        source = SelectionPlayback(selection, RotatePolicy())
        pool = set(selection.playable_pool())
        for _ in range(10):
            source.rotate()
            assert source.playing in pool

    def test_no_immediate_repeat_when_two_or_more(self) -> None:
        source = SelectionPlayback(_union(), RotatePolicy())
        for _ in range(10):
            before = source.playing
            source.rotate()
            assert source.playing != before

    def test_singleton_selection_replays(self) -> None:
        selection = Selection.from_albums([("album-a", (Part("001.mp3", 1),))])
        source = SelectionPlayback(selection, RotatePolicy())
        only = source.playing
        source.rotate()
        assert source.playing == only


class TestPosition:
    def test_position_begins_at_one(self) -> None:
        source = SelectionPlayback(_union(), RotatePolicy())
        assert source.position == 1

    def test_position_agrees_with_the_scanned_index_across_rotations(self) -> None:
        selection = _union()
        source = SelectionPlayback(selection, RotatePolicy())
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
        source = SelectionPlayback(Selection.from_albums([]), RotatePolicy())
        assert source.position is None


class TestReadsFinishedTracksAtEachPick:
    def test_a_track_finished_mid_play_is_picked_next(self) -> None:
        # Playback never hears of a creation: it reads the album at each pick,
        # so a track finished while the first plays is the next one picked.
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)), AvoidRepeatPolicy())
        shelf.parts.append(Part("002.mp3", 2))
        source.rotate()
        assert source.playing == Part("album-a/002.mp3", 2)

    def test_an_empty_album_starts_with_nothing_playing(self) -> None:
        shelf = GrowingShelf("album-a", [])
        source = SelectionPlayback(Selection((shelf,)), AvoidRepeatPolicy())
        assert source.playing is None

    def test_the_cue_holds_the_playing_part(self) -> None:
        source = SelectionPlayback(_union(), RotatePolicy())
        assert source.cue is not None
        assert source.cue.part == source.playing

    def test_replaying_a_sole_part_is_a_new_cue(self) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)), AvoidRepeatPolicy())
        before = source.cue
        source.rotate()
        assert source.cue is not before


class TestEmptyBoundary:
    def test_empty_selection_holds_no_cursor(self) -> None:
        source = SelectionPlayback(Selection.from_albums([]), RotatePolicy())
        assert source.playing is None
        assert source.cue is None

    def test_rotate_on_empty_is_a_no_op(self) -> None:
        source = SelectionPlayback(Selection.from_albums([]), RotatePolicy())
        source.rotate()
        assert source.playing is None

    def test_rotate_after_the_album_emptied_stops_the_cursor(self) -> None:
        # An album deleted outside ``remove`` empties the pool mid-play; the
        # stale part must not be replayed forever.
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)), AvoidRepeatPolicy())
        shelf.parts.clear()
        source.rotate()
        assert source.playing is None

    def test_an_emptied_selection_has_no_cue(self) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)), AvoidRepeatPolicy())
        shelf.parts.clear()
        source.rotate()
        assert source.cue is None

    def test_an_emptied_selection_says_why_it_stopped(self) -> None:
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)), AvoidRepeatPolicy())
        shelf.parts.clear()
        source.rotate()
        assert source.stopped_reason == "no finished tracks are left to play"


def _single_album() -> Selection:
    return Selection.from_albums(
        [("album-a", (Part("001.mp3", 1), Part("002.mp3", 2), Part("003.mp3", 3)))]
    )


class TestDeterministicStep:
    """The user transport step (Z ``Next``/``Prev``): deterministic, stalls at bounds.

    Distinct from :meth:`rotate` (the loop's shuffle auto-advance, Fork C): the
    step walks the ordered pool by one. Next is a no-op at the last part (``T5``)
    and prev starts the first part again.
    """

    def test_step_forward_advances_by_one(self) -> None:
        source = SelectionPlayback(_single_album(), RotatePolicy())
        assert source.position == 1
        source.step_forward()
        assert source.position == 2
        source.step_forward()
        assert source.position == 3

    def test_step_back_retreats_by_one(self) -> None:
        source = SelectionPlayback(_single_album(), RotatePolicy())
        source.step_forward()
        source.step_forward()  # at part 3
        source.step_back()
        assert source.position == 2

    def test_t5_next_at_last_part_is_a_no_op(self) -> None:
        source = SelectionPlayback(_single_album(), RotatePolicy())
        source.step_forward()
        source.step_forward()  # at part 3 (the last)
        held = source.playing
        source.step_forward()  # next at M stalls -- unlike rotate, it does not wrap
        assert source.position == 3
        assert source.playing == held

    def test_prev_at_the_first_part_starts_it_again(self) -> None:
        source = SelectionPlayback(_single_album(), RotatePolicy())
        before = source.cue
        assert before is not None
        assert source.step_back() is True
        assert source.playing == before.part
        assert source.cue is not before

    def test_step_on_empty_is_a_no_op(self) -> None:
        source = SelectionPlayback(Selection.from_albums([]), RotatePolicy())
        source.step_forward()
        source.step_back()
        assert source.playing is None


class TestStepAfterThePartLeftTheAlbum:
    """The playing part is no longer in the album: a step starts its first part."""

    @staticmethod
    def _orphaned(remaining: list[Part]) -> SelectionPlayback:
        """Return playback whose part 1 left an album that now holds *remaining*."""
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)), RotatePolicy())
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
        source = SelectionPlayback(Selection((_CountingShelf(),)), RotatePolicy())
        _CountingShelf.reads = 0
        place = source.place()
        assert (place, _CountingShelf.reads) == ((1, 2), 1)

    def test_a_loaded_track_gone_from_the_pool_has_no_place(self) -> None:
        # Part N of M must keep N <= M: a track the pool no longer holds has
        # no position, and asking must not fail.
        shelf = GrowingShelf("album-a", [Part("001.mp3", 1)])
        source = SelectionPlayback(Selection((shelf,)), AvoidRepeatPolicy())
        shelf.parts.clear()
        assert source.place() is None

    def test_nothing_playing_has_no_place(self) -> None:
        source = SelectionPlayback(Selection(()), RotatePolicy())
        assert source.place() is None
