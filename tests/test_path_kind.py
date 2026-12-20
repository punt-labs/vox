"""Tests for punt_vox.setup.path_kind.PathKind."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from punt_vox.setup.path_kind import PathKind

if TYPE_CHECKING:
    from pathlib import Path


def test_a_path_with_nothing_there_is_absent(tmp_path: Path) -> None:
    assert PathKind.of(tmp_path / "nothing") is PathKind.ABSENT


def test_a_path_below_a_file_is_absent(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x", encoding="utf-8")
    assert PathKind.of(tmp_path / "file" / "below") is PathKind.ABSENT


def test_a_regular_file_is_a_file(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x", encoding="utf-8")
    assert PathKind.of(tmp_path / "file") is PathKind.FILE


def test_a_directory_is_a_directory(tmp_path: Path) -> None:
    assert PathKind.of(tmp_path) is PathKind.DIRECTORY


def test_a_link_to_a_file_is_followed_to_a_file(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x", encoding="utf-8")
    (tmp_path / "link").symlink_to(tmp_path / "file")
    assert PathKind.of(tmp_path / "link") is PathKind.FILE


def test_a_link_that_leads_nowhere_is_a_dangling_link(tmp_path: Path) -> None:
    (tmp_path / "link").symlink_to(tmp_path / "nowhere")
    assert PathKind.of(tmp_path / "link") is PathKind.DANGLING_LINK


def test_a_link_loop_is_a_dangling_link(tmp_path: Path) -> None:
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    assert PathKind.of(tmp_path / "a") is PathKind.DANGLING_LINK


def test_a_pipe_is_neither_file_nor_directory(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe")
    assert PathKind.of(tmp_path / "pipe") is PathKind.OTHER


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches every directory")
def test_an_unsearchable_parent_raises_instead_of_reading_as_absent(
    tmp_path: Path,
) -> None:
    (tmp_path / "locked").mkdir()
    (tmp_path / "locked" / "file").write_text("x", encoding="utf-8")
    (tmp_path / "locked").chmod(0o000)
    try:
        with pytest.raises(PermissionError):
            PathKind.of(tmp_path / "locked" / "file")
    finally:
        (tmp_path / "locked").chmod(0o700)
