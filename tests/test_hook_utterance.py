"""Tests for an utterance: a hook text at its sender sequence."""

from __future__ import annotations

from punt_vox.daemon.hook_exchanges.utterance import Utterance


def test_keep_first_leaves_an_earlier_text_in_place() -> None:
    store = {3: "first"}
    Utterance(3, "second").keep_first(store)
    Utterance(4, "other").keep_first(store)
    assert store == {3: "first", 4: "other"}


def test_keep_replaces_an_earlier_text() -> None:
    store = {3: "first"}
    Utterance(3, "second").keep(store)
    assert store == {3: "second"}


def test_the_opener_is_the_newest_start_before_it() -> None:
    assert Utterance(7, "x").opener([1, 5, 9]) == 5
    assert Utterance(5, "x").opener([1, 5, 9]) == 1


def test_an_utterance_before_every_start_has_no_opener() -> None:
    assert Utterance(1, "x").opener([1, 5]) is None
    assert Utterance(1, "x").opener([]) is None
