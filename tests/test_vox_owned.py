"""What vox owns refuses a host write that would land on it, by path and by identity."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from punt_vox.pinned_directory import PinnedDirectory
from punt_vox.vox_owned import VoxOwned


def _owned(tmp_path: Path) -> VoxOwned:
    return VoxOwned(
        tmp_path / "CLAUDE.md",
        (tmp_path / "vox",),
        (tmp_path / "docs" / "guide.md",),
    )


def test_a_target_inside_an_owned_directory_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="vox's own directory"):
        _owned(tmp_path).refuse_path(tmp_path / "vox" / "a" / "x.md")


def test_an_owned_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="a file vox writes"):
        _owned(tmp_path).refuse_path(tmp_path / "docs" / "guide.md")


def test_any_other_target_is_accepted(tmp_path: Path) -> None:
    _owned(tmp_path).refuse_path(tmp_path / "docs" / "other.md")


def test_a_hard_link_to_an_owned_file_is_refused_by_identity(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "owned.md").write_text("x\n", encoding="utf-8")
    (tmp_path / "docs" / "guide.md").hardlink_to(tmp_path / "other" / "owned.md")
    owned = VoxOwned(tmp_path / "CLAUDE.md", (), (tmp_path / "other" / "owned.md",))
    with (
        PinnedDirectory.opened(tmp_path / "docs", create=False) as directory,
        pytest.raises(ValueError, match="a file vox writes"),
    ):
        owned.refuse_pinned(directory, "guide.md", root=directory.identity)


def test_a_directory_below_an_owned_one_is_refused_by_identity(tmp_path: Path) -> None:
    (tmp_path / "vox" / "inner").mkdir(parents=True)
    top = os.stat(tmp_path)
    with (
        PinnedDirectory.opened(tmp_path / "vox" / "inner", create=False) as directory,
        pytest.raises(ValueError, match="vox's own directory"),
    ):
        _owned(tmp_path).refuse_pinned(
            directory, "x.md", root=(top.st_dev, top.st_ino)
        )


def test_an_unowned_directory_and_entry_are_accepted_by_identity(
    tmp_path: Path,
) -> None:
    (tmp_path / "docs").mkdir()
    with PinnedDirectory.opened(tmp_path / "docs", create=False) as directory:
        _owned(tmp_path).refuse_pinned(directory, "other.md", root=directory.identity)
