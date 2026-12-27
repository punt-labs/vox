"""require_own_checkout proves a recorded path is still its worker's checkout."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from punt_vox.daemon.workers.own_checkout import require_own_checkout


def _worktree(tmp_path: Path) -> Path:
    path = tmp_path / "workers" / str(uuid4()) / "worktree"
    path.mkdir(parents=True)
    return path


def test_an_empty_directory_is_the_workers_own(tmp_path: Path) -> None:
    require_own_checkout(tmp_path / "repo", _worktree(tmp_path))


def test_a_missing_directory_is_the_workers_own(tmp_path: Path) -> None:
    path = _worktree(tmp_path)
    path.rmdir()

    require_own_checkout(tmp_path / "repo", path)


def test_a_checkout_linked_into_the_project_is_the_workers_own(
    tmp_path: Path,
) -> None:
    project = tmp_path / "repo"
    path = _worktree(tmp_path)
    (path / ".git").write_text(f"gitdir: {project}/.git/worktrees/x\n")
    (path / "w.txt").write_text("work\n")

    require_own_checkout(project, path)


def test_a_relative_link_into_the_project_is_the_workers_own(
    tmp_path: Path,
) -> None:
    project = tmp_path / "repo"
    path = _worktree(tmp_path)
    (path / ".git").write_text("gitdir: ../../../repo/.git/worktrees/x\n")
    (path / "w.txt").write_text("work\n")

    require_own_checkout(project, path)


def test_files_with_no_link_are_someone_elses(tmp_path: Path) -> None:
    path = _worktree(tmp_path)
    (path / "keep.txt").write_text("not the worker's\n")

    with pytest.raises(ValueError, match="not a checkout"):
        require_own_checkout(tmp_path / "repo", path)


def test_a_failed_launchs_files_with_no_link_are_left_to_the_debris_check(
    tmp_path: Path,
) -> None:
    path = _worktree(tmp_path)
    (path / "a.txt").write_text("orig\n")

    require_own_checkout(tmp_path / "repo", path, launched=False)


def test_a_link_to_another_repository_is_someone_elses(tmp_path: Path) -> None:
    path = _worktree(tmp_path)
    (path / ".git").write_text(f"gitdir: {tmp_path}/other/.git/worktrees/x\n")

    with pytest.raises(ValueError, match="another repository"):
        require_own_checkout(tmp_path / "repo", path)


def test_a_symlinked_parent_is_not_the_workers_path(tmp_path: Path) -> None:
    real = tmp_path / "elsewhere"
    (real / "worktree").mkdir(parents=True)
    (tmp_path / "workers").mkdir()
    owner = tmp_path / "workers" / str(uuid4())
    owner.symlink_to(real)

    with pytest.raises(ValueError, match="not the worker's own worktree"):
        require_own_checkout(tmp_path / "repo", owner / "worktree")
