"""Tests for the active-source context holder and the selection backing it.

``locate`` names a Part's album directory and its manifest file name; the mpv
player checks that name on disk (see ``test_mpv_program_player.py``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.daemon.programs.active_context import ActiveContext, ActiveSelection
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.part_location import PartLocation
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
    def test_locators_name_every_album_the_selection_spans(self) -> None:
        active = ActiveSelection(Path("/music"), _selection(), "radio")
        assert active.locators == frozenset({"album-a", "album-b"})

    def test_locate_names_each_part_under_root(self, tmp_path: Path) -> None:
        active = ActiveSelection(tmp_path, _selection(), "radio")
        first = _selection().parts[0]
        assert active.locate(first.playable) == PartLocation(
            tmp_path / "album-a", "001.mp3"
        )

    def test_colliding_filenames_resolve_to_distinct_paths(
        self, tmp_path: Path
    ) -> None:
        selection = _selection()
        active = ActiveSelection(tmp_path, selection, "radio")
        a_first = selection.parts[0].playable  # album-a/001.mp3
        b_first = selection.parts[2].playable  # album-b/001.mp3
        assert active.locate(a_first) != active.locate(b_first)

    def test_locate_refuses_a_part_outside_the_selection(self, tmp_path: Path) -> None:
        active = ActiveSelection(tmp_path, _selection(), "radio")
        with pytest.raises(ValueError, match="not in the selection"):
            active.locate(Part("009.mp3", 9))


class TestLiveParts:
    def test_a_part_finished_after_play_resolves(self, tmp_path: Path) -> None:
        shelf: list[Part] = [Part("001.mp3", 1)]
        selection = Selection((GrowingShelf("album-a", shelf),))
        active = ActiveSelection(tmp_path, selection, "album-a")
        shelf.append(Part("002.mp3", 2))
        late = selection.parts[1].playable
        assert active.locate(late) == PartLocation(tmp_path / "album-a", "002.mp3")


class TestActiveContext:
    def test_idle_context_has_no_current(self) -> None:
        ctx = ActiveContext()
        assert ctx.current is None
        assert ctx.name() is None

    def test_locate_raises_while_idle(self) -> None:
        with pytest.raises(RuntimeError, match="no active source"):
            ActiveContext().locate(Part("001.mp3", 1))

    def test_switch_activates_the_selection(self, tmp_path: Path) -> None:
        ctx = ActiveContext()
        active = ActiveSelection(tmp_path, _selection(), "radio")
        ctx.switch(active)
        first = _selection().parts[0].playable
        assert ctx.locate(first) == PartLocation(tmp_path / "album-a", "001.mp3")

    def test_clear_returns_to_idle(self, tmp_path: Path) -> None:
        ctx = ActiveContext()
        ctx.switch(ActiveSelection(tmp_path, _selection(), "radio"))
        ctx.clear()
        assert ctx.current is None
