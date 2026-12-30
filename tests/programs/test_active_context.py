"""Tests for the active-source context holder and the selection backing it."""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.daemon.programs.active_context import ActiveContext, ActiveSelection
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.selection import Selection

from .conftest import GrowingShelf


def _selection() -> Selection:
    return Selection.from_albums(
        [
            ("album-a", (Part("001.mp3", 1), Part("002.mp3", 2))),
            ("album-b", (Part("001.mp3", 1),)),
        ]
    )


class TestActiveSelection:
    def test_find_tells_two_tracks_with_one_file_name_apart(self) -> None:
        selection = _selection()
        active = ActiveSelection(selection, "radio")
        found = [active.find(part) for part in selection.playable_pool()]
        assert [(one.locator, one.part.identity) for one in found] == [
            ("album-a", "001.mp3"),
            ("album-a", "002.mp3"),
            ("album-b", "001.mp3"),
        ]

    def test_find_refuses_a_part_outside_the_selection(self) -> None:
        active = ActiveSelection(_selection(), "radio")
        with pytest.raises(ValueError, match="not in the selection"):
            active.find(Part("009.mp3", 9))


class TestLiveParts:
    def test_a_part_finished_after_play_is_found(self) -> None:
        shelf: list[Part] = [Part("001.mp3", 1)]
        selection = Selection((GrowingShelf("album-a", shelf),))
        active = ActiveSelection(selection, "album-a")
        shelf.append(Part("002.mp3", 2))
        late = selection.parts[1]
        assert active.find(late.playable) == late


class TestActiveContext:
    def test_idle_context_has_no_current(self) -> None:
        ctx = ActiveContext(Path("/music"))
        assert ctx.current is None
        assert ctx.name() is None

    def test_find_raises_while_idle(self) -> None:
        with pytest.raises(RuntimeError, match="no active source"):
            ActiveContext(Path("/music")).find(Part("001.mp3", 1))

    def test_switch_activates_the_selection(self) -> None:
        ctx = ActiveContext(Path("/music"))
        ctx.switch(ActiveSelection(_selection(), "radio"))
        first = _selection().parts[0]
        assert ctx.find(first.playable) == first

    def test_clear_returns_to_idle(self) -> None:
        ctx = ActiveContext(Path("/music"))
        ctx.switch(ActiveSelection(_selection(), "radio"))
        ctx.clear()
        assert ctx.current is None
