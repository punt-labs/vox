"""Tests for ``PlayOrder`` -- which part follows, and which one was before."""

from __future__ import annotations

import itertools
from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

import pytest

from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.play_order import PlayOrder

if TYPE_CHECKING:
    from collections.abc import Sequence

_ALBUM = tuple(Part(f"a/{n:03d}.mp3", n) for n in range(1, 5))
_ONE, _TWO, _THREE, _FOUR = _ALBUM


@final
class _Listener:
    """Someone who plays an album, changes the settings, and notes what is heard."""

    __slots__ = ("_settings", "heard", "order", "pool")
    _settings: PlaybackSettings
    heard: list[Part | None]
    order: PlayOrder
    pool: tuple[Part, ...]

    def __new__(cls, start: Part = _ONE, *, takes_last: bool = False) -> Self:
        self = super().__new__(cls)
        self._settings = PlaybackSettings()
        self.pool = _ALBUM
        self.heard = [start]
        if takes_last:
            self.order = PlayOrder(lambda: self._settings, _place, _last)
        else:
            self.order = PlayOrder(lambda: self._settings, _place)
        self.order.start(start)
        return self

    def shuffle(self, *, on: bool) -> None:
        self._settings = replace(self._settings, shuffle=on)

    def repeat(self, *, on: bool) -> None:
        self._settings = replace(self._settings, repeat=on)

    def next(self, times: int = 1) -> Part | None:
        for _ in range(times):
            self.heard.append(self.order.advance(self.pool))
        return self.heard[-1]

    def back(self) -> Part | None:
        self.heard.append(self.order.go_back(self.pool))
        return self.heard[-1]


def _place(part: Part) -> tuple[int, int]:
    return 0, part.index


def _last(parts: Sequence[Part]) -> Part:
    return parts[-1]


class TestInOrder:
    def test_the_parts_follow_one_another_and_then_nothing_does(self) -> None:
        listener = _Listener()
        listener.next(4)
        assert listener.heard == [*_ALBUM, None]

    def test_repeat_starts_the_program_again(self) -> None:
        listener = _Listener(_FOUR)
        listener.repeat(on=True)
        listener.next(5)
        assert listener.heard == [_FOUR, *_ALBUM, _ONE]

    def test_repeat_plays_a_sole_part_again(self) -> None:
        listener = _Listener()
        listener.repeat(on=True)
        listener.pool = (_ONE,)
        assert listener.next() == _ONE

    def test_a_part_finished_meanwhile_takes_its_place(self) -> None:
        listener = _Listener(_ONE)
        listener.pool = (_ONE, _THREE)
        listener.pool = _ALBUM
        assert listener.next() == _TWO

    def test_previous_is_the_part_before(self) -> None:
        assert _Listener(_THREE).back() == _TWO

    def test_nothing_is_before_the_first_part_so_it_starts_again(self) -> None:
        assert _Listener(_ONE).back() == _ONE

    def test_a_part_that_left_the_album_is_followed_by_the_next_higher(self) -> None:
        listener = _Listener(_TWO)
        listener.pool = (_ONE, _FOUR)
        assert listener.next() == _FOUR

    def test_the_last_part_ends_the_album_after_it_left_it(self) -> None:
        listener = _Listener(_FOUR)
        listener.pool = (_ONE, _TWO)
        assert not listener.order.has_next(listener.pool)
        assert listener.next() is None

    def test_repeat_then_starts_the_album_again(self) -> None:
        listener = _Listener(_FOUR)
        listener.repeat(on=True)
        listener.pool = (_ONE, _TWO)
        assert listener.next() == _ONE

    def test_before_a_part_that_left_the_album_is_the_next_lower(self) -> None:
        listener = _Listener(_FOUR)
        listener.pool = (_ONE, _TWO)
        assert listener.back() == _TWO

    def test_a_file_that_took_its_number_neither_follows_nor_comes_before(self) -> None:
        remade = Part("a/remade.mp3", 2)
        listener = _Listener(_TWO)
        listener.pool = (_ONE, remade, _THREE)
        assert listener.next() == _THREE
        listener = _Listener(_TWO)
        listener.pool = (_ONE, remade, _THREE)
        assert listener.back() == _ONE


class TestHasNext:
    @pytest.mark.parametrize("shuffle", [False, True])
    def test_it_says_what_the_next_move_will_find(self, *, shuffle: bool) -> None:
        listener = _Listener()
        listener.shuffle(on=shuffle)
        for _ in range(4):
            expected = listener.order.has_next(listener.pool)
            assert (listener.next() is not None) is expected
        assert listener.heard[-1] is None

    @pytest.mark.parametrize("shuffle", [False, True])
    def test_repeat_always_has_a_next(self, *, shuffle: bool) -> None:
        listener = _Listener(_FOUR)
        listener.repeat(on=True)
        listener.shuffle(on=shuffle)
        for _ in range(9):
            assert listener.order.has_next(listener.pool)
            listener.next()

    def test_an_empty_album_has_none_even_on_repeat(self) -> None:
        listener = _Listener()
        listener.repeat(on=True)
        assert not listener.order.has_next(())

    def test_asking_moves_nothing(self) -> None:
        listener = _Listener()
        listener.order.has_next(listener.pool)
        assert listener.next() == _TWO


class TestShuffle:
    def test_every_part_plays_once_and_then_nothing_follows(self) -> None:
        listener = _Listener(_THREE)
        listener.shuffle(on=True)
        listener.next(4)
        *heard, end = listener.heard
        assert end is None
        assert len(heard) == len(_ALBUM)
        assert set(heard) == set(_ALBUM)

    def test_the_order_is_not_the_same_every_time(self) -> None:
        orders: set[tuple[Part | None, ...]] = set()
        for _ in range(200):
            listener = _Listener()
            listener.shuffle(on=True)
            listener.next(3)
            orders.add(tuple(listener.heard))
        assert len(orders) == 6  # every order of the other three

    def test_repeat_goes_on_and_never_plays_a_part_twice_in_a_row(self) -> None:
        listener = _Listener()
        listener.shuffle(on=True)
        listener.repeat(on=True)
        listener.next(400)
        heard = listener.heard
        assert None not in heard
        assert all(one != two for one, two in itertools.pairwise(heard))

    def test_two_parts_on_repeat_take_turns(self) -> None:
        listener = _Listener()
        listener.shuffle(on=True)
        listener.repeat(on=True)
        listener.pool = (_ONE, _TWO)
        listener.next(3)
        assert listener.heard == [_ONE, _TWO, _ONE, _TWO]

    def test_turned_on_part_way_it_leaves_out_what_was_heard(self) -> None:
        listener = _Listener()
        listener.next()
        listener.shuffle(on=True)
        listener.next(3)
        assert set(listener.heard[2:4]) == {_THREE, _FOUR}
        assert listener.heard[4] is None

    def test_turned_off_part_way_the_part_after_this_one_follows(self) -> None:
        listener = _Listener(takes_last=True)
        listener.shuffle(on=True)
        listener.next(2)
        listener.shuffle(on=False)
        assert listener.heard[-1] == _THREE
        assert listener.next() == _FOUR

    def test_a_part_finished_meanwhile_is_played_too(self) -> None:
        listener = _Listener()
        listener.shuffle(on=True)
        listener.pool = (_ONE, _TWO)
        listener.next()
        assert not listener.order.has_next(listener.pool)
        listener.pool = (_ONE, _TWO, _THREE)
        assert listener.next() == _THREE


class TestPreviousOnShuffle:
    def test_it_goes_back_through_the_parts_heard(self) -> None:
        listener = _Listener(_TWO)
        listener.shuffle(on=True)
        listener.next(2)
        _, second, _ = listener.heard
        assert (listener.back(), listener.back()) == (second, _TWO)

    def test_with_nothing_before_the_part_starts_again(self) -> None:
        listener = _Listener(_THREE)
        listener.shuffle(on=True)
        assert (listener.back(), listener.back()) == (_THREE, _THREE)

    def test_the_part_that_was_left_can_still_follow(self) -> None:
        listener = _Listener()
        listener.shuffle(on=True)
        listener.next(3)
        last = listener.heard[-1]
        listener.back()
        assert listener.next() == last

    def test_it_reaches_the_round_before(self) -> None:
        listener = _Listener()
        listener.shuffle(on=True)
        listener.repeat(on=True)
        listener.next(4)  # the fourth begins the second round
        assert listener.back() == listener.heard[3]

    def test_a_part_that_left_the_album_is_passed_over(self) -> None:
        listener = _Listener(takes_last=True)
        listener.shuffle(on=True)
        listener.next(2)
        assert listener.heard == [_ONE, _FOUR, _THREE]
        listener.pool = (_ONE, _TWO, _THREE)
        assert listener.back() == _ONE

    def test_an_emptied_album_has_nothing_before(self) -> None:
        listener = _Listener()
        listener.shuffle(on=True)
        listener.pool = ()
        assert listener.back() is None
