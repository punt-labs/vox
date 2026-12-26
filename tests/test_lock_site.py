"""Tests for ``LockSite``: a lock taken inside a directory reached without a link."""

from __future__ import annotations

from pathlib import Path

import pytest

from punt_vox.core.gitignore_entry import LockSite
from punt_vox.core.sibling_lock import SiblingLock


def _site(repo: Path) -> LockSite:
    lock = SiblingLock(
        repo / ".gitignore", lock_path=repo / ".punt-labs" / "local" / "vox" / "x.lock"
    )
    return LockSite(repo, lock)


def test_holding_makes_the_directories_and_takes_the_lock(tmp_path: Path) -> None:
    site = _site(tmp_path)

    with site.holding():
        assert site.lock_path.is_file()


def test_a_linked_directory_on_the_way_is_refused_and_nothing_is_made(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".punt-labs").symlink_to(outside, target_is_directory=True)
    site = _site(repo)

    with pytest.raises(ValueError, match="symlink"):
        site.refuse_links()
    with pytest.raises(ValueError, match="symlink"), site.holding():
        pass

    assert list(outside.iterdir()) == []


def test_a_directory_swapped_for_a_link_after_the_check_is_not_entered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = tmp_path / "repo"
    (repo / ".punt-labs" / "local").mkdir(parents=True)
    site = _site(repo)
    site.refuse_links()
    (repo / ".punt-labs" / "local").rename(repo / "moved")
    (repo / ".punt-labs" / "local").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"), site.holding():
        pass

    assert list(outside.iterdir()) == []
