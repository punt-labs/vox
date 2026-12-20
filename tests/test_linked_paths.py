"""Tests for the link-free path check (``LinkFreePaths``)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from punt_vox.setup.linked_paths import LinkFreePaths


def test_absent_and_plain_paths_pass(tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    LinkFreePaths(
        tmp_path,
        tmp_path / ".claude" / "settings.json",
        tmp_path / ".punt-labs" / "vox" / "enabled",
    ).refuse_links()


@pytest.mark.parametrize("linked", [".punt-labs", ".punt-labs/vox"])
def test_a_linked_directory_on_the_way_is_refused(tmp_path: Path, linked: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = tmp_path / "repo"
    (repo / ".punt-labs").mkdir(parents=True)
    link = repo / linked
    if linked == ".punt-labs":
        link.rmdir()
    link.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match=re.escape(f"{link} is a symlink")):
        LinkFreePaths(repo, repo / ".punt-labs" / "vox" / "enabled").refuse_links()


def test_a_linked_leaf_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "target.json"
    target.write_text("{}\n", encoding="utf-8")
    (tmp_path / "settings.json").symlink_to(target)

    with pytest.raises(ValueError, match=r"settings\.json is a symlink"):
        LinkFreePaths(tmp_path, tmp_path / "settings.json").refuse_links()


def test_a_path_outside_the_root_is_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    with pytest.raises(ValueError, match="outside the repository"):
        LinkFreePaths(repo, tmp_path / "elsewhere").refuse_links()


def test_a_link_in_the_root_itself_is_not_the_checkouts_doing(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    root = tmp_path / "root"
    root.symlink_to(real, target_is_directory=True)
    LinkFreePaths(root, root / ".claude" / "settings.json").refuse_links()
