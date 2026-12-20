"""Tests for punt_vox.setup.written_paths.WrittenPaths."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.setup.written_paths import WrittenPaths

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _paths(root: Path, *, exclude: Callable[[], Path] | None = None) -> WrittenPaths:
    return WrittenPaths(
        root,
        root / ".punt-labs" / "vox" / "enabled",
        root / ".claude" / "settings.json",
        (root / ".punt-labs" / "local" / "vox" / "disabled", root / "CLAUDE.md"),
        exclude,
    )


def test_the_deposits_are_both_scopes_vox_directories(tmp_path: Path) -> None:
    assert _paths(tmp_path).deposits() == (
        tmp_path / ".punt-labs" / "vox",
        tmp_path / ".punt-labs" / "local" / "vox",
    )


def test_project_scope_rewrites_settings_and_gitignore_only(tmp_path: Path) -> None:
    assert _paths(tmp_path).written_files() == (
        tmp_path / ".claude" / "settings.json",
        tmp_path / ".gitignore",
    )


def test_personal_scope_also_rewrites_gits_exclude_file(tmp_path: Path) -> None:
    exclude = tmp_path / ".git" / "info" / "exclude"
    assert _paths(tmp_path, exclude=lambda: exclude).written_files() == (
        tmp_path / ".claude" / "settings.json",
        tmp_path / ".gitignore",
        exclude,
    )


def test_personal_targets_keep_the_deposited_files_between_the_markers(
    tmp_path: Path,
) -> None:
    deposited = [tmp_path / "guide.md", tmp_path / "inventory"]
    assert _paths(tmp_path).personal_targets(deposited) == (
        tmp_path / ".punt-labs" / "vox" / "enabled",
        *deposited,
        tmp_path / ".punt-labs" / "local" / "vox" / "disabled",
        tmp_path / "CLAUDE.md",
        tmp_path / ".claude" / "settings.json",
    )


def test_a_path_behind_a_link_is_refused(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(ValueError, match="is a symlink"):
        _paths(tmp_path).refuse_links(tmp_path / "link" / "file")


def test_a_path_outside_the_repository_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    with pytest.raises(ValueError, match="outside the repository"):
        _paths(root).refuse_links(tmp_path / "elsewhere")


def test_plain_paths_are_accepted(tmp_path: Path) -> None:
    _paths(tmp_path).refuse_links(tmp_path / "a" / "b")


def test_a_lock_path_that_is_a_directory_is_refused(tmp_path: Path) -> None:
    (tmp_path / "x.lock").mkdir()
    with pytest.raises(ValueError, match="lock"):
        _paths(tmp_path).refuse_unlockable(tmp_path / "x.lock")


def test_an_absent_or_regular_lock_path_is_accepted(tmp_path: Path) -> None:
    (tmp_path / "held.lock").write_text("", encoding="utf-8")
    _paths(tmp_path).refuse_unlockable(tmp_path / "held.lock", tmp_path / "free.lock")
