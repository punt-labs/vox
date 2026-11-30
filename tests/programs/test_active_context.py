"""Tests for the active-source context holder and the selection backing it.

``locate`` runs the shared containment gate (F2): the untrusted manifest file
identity must resolve to a regular file inside the album directory, so these
tests write real files under ``tmp_path`` and assert a symlink or an escaping
identity is refused before the path could reach ``loadfile``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from punt_vox.voxd.programs.active_context import ActiveContext, ActiveSelection
from punt_vox.voxd.programs.part import Part
from punt_vox.voxd.programs.selection import Selection


@dataclass(frozen=True, slots=True)
class _GrowingShelf:
    """A shelf whose parts the test appends to, as a creation would."""

    locator: str
    parts: list[Part]

    def ready_parts(self) -> tuple[Part, ...]:
        return tuple(self.parts)


def _album_dir(root: Path, name: str, *files: str) -> Path:
    """Create ``root/name`` with each file as a real regular file; return the dir."""
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    for filename in files:
        (directory / filename).write_bytes(b"audio")
    return directory


def _selection() -> Selection:
    return Selection.from_albums(
        [
            ("album-a", (Part("001.mp3", 1), Part("002.mp3", 2))),
            ("album-b", (Part("001.mp3", 1),)),
        ]
    )


class TestActiveSelection:
    def test_locate_resolves_each_part_under_root(self, tmp_path: Path) -> None:
        _album_dir(tmp_path, "album-a", "001.mp3", "002.mp3")
        active = ActiveSelection(tmp_path, _selection(), "radio")
        first = _selection().parts[0]
        assert active.locate(first.playable) == tmp_path / "album-a" / "001.mp3"

    def test_colliding_filenames_resolve_to_distinct_paths(
        self, tmp_path: Path
    ) -> None:
        _album_dir(tmp_path, "album-a", "001.mp3", "002.mp3")
        _album_dir(tmp_path, "album-b", "001.mp3")
        selection = _selection()
        active = ActiveSelection(tmp_path, selection, "radio")
        a_first = selection.parts[0].playable  # album-a/001.mp3
        b_first = selection.parts[2].playable  # album-b/001.mp3
        assert active.locate(a_first) != active.locate(b_first)

    def test_locate_refuses_a_symlink_part(self, tmp_path: Path) -> None:
        # A selection part whose on-disk file is a symlink out of the album is
        # refused, so a crafted saved album cannot redirect loadfile.
        directory = _album_dir(tmp_path, "album-a", "002.mp3")
        (tmp_path / "outside.mp3").write_bytes(b"outside")
        (directory / "001.mp3").symlink_to(tmp_path / "outside.mp3")
        active = ActiveSelection(tmp_path, _selection(), "radio")
        with pytest.raises(ValueError, match="part name"):
            active.locate(_selection().parts[0].playable)


class TestLiveParts:
    def test_a_part_finished_after_play_resolves(self, tmp_path: Path) -> None:
        shelf: list[Part] = [Part("001.mp3", 1)]
        selection = Selection((_GrowingShelf("album-a", shelf),))
        active = ActiveSelection(tmp_path, selection, "album-a")
        _album_dir(tmp_path, "album-a", "001.mp3", "002.mp3")
        shelf.append(Part("002.mp3", 2))
        late = selection.parts[1].playable
        assert active.locate(late) == tmp_path / "album-a" / "002.mp3"


class TestActiveContext:
    def test_idle_context_has_no_current(self) -> None:
        ctx = ActiveContext()
        assert ctx.current is None
        assert ctx.name() is None

    def test_locate_raises_while_idle(self) -> None:
        with pytest.raises(RuntimeError, match="no active source"):
            ActiveContext().locate(Part("001.mp3", 1))

    def test_switch_activates_the_selection(self, tmp_path: Path) -> None:
        _album_dir(tmp_path, "album-a", "001.mp3", "002.mp3")
        ctx = ActiveContext()
        active = ActiveSelection(tmp_path, _selection(), "radio")
        ctx.switch(active)
        first = _selection().parts[0].playable
        assert ctx.locate(first) == tmp_path / "album-a" / "001.mp3"

    def test_clear_returns_to_idle(self, tmp_path: Path) -> None:
        ctx = ActiveContext()
        ctx.switch(ActiveSelection(tmp_path, _selection(), "radio"))
        ctx.clear()
        assert ctx.current is None
