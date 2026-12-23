"""BranchStatus asks git what a worker's branch and checkout hold."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from _host_tools import GIT

from punt_vox.daemon.workers.branch_status import BranchStatus
from punt_vox.daemon.workers.worker_checkout import WorkerCheckout

_IDENT = ("-c", "user.email=t@t", "-c", "user.name=t")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, *_IDENT, "commit", "-q", "--allow-empty", "-m", "root")
    return root


def _worktree(repo: Path, tmp_path: Path, branch: str = "work") -> Path:
    tree = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "-b", branch, str(tree))
    return tree


def _commit(tree: Path, name: str) -> None:
    (tree / name).write_text(name)
    _git(tree, "add", name)
    _git(tree, *_IDENT, "commit", "-q", "-m", name)


@pytest.mark.subprocess
def test_has_branch_tells_present_from_absent(repo: Path) -> None:
    assert BranchStatus.has_branch(repo, "main")
    assert not BranchStatus.has_branch(repo, "nope")


@pytest.mark.subprocess
def test_has_branch_raises_when_git_cannot_answer(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="git show-ref failed"):
        BranchStatus.has_branch(tmp_path, "main")


@pytest.mark.subprocess
def test_a_fresh_worktree_has_nothing_unsaved(repo: Path, tmp_path: Path) -> None:
    tree = _worktree(repo, tmp_path)
    work = BranchStatus.unsaved(WorkerCheckout(repo, tree, "work"))
    assert (work.commits, work.dirty, work.ignored, work.base) == (0, False, (), "main")


@pytest.mark.subprocess
def test_commits_on_the_branch_are_counted(repo: Path, tmp_path: Path) -> None:
    tree = _worktree(repo, tmp_path)
    _commit(tree, "a.txt")
    _commit(tree, "b.txt")
    assert BranchStatus.unsaved(WorkerCheckout(repo, tree, "work")).commits == 2


@pytest.mark.subprocess
def test_the_default_branch_is_origin_head_when_there_is_one(
    repo: Path, tmp_path: Path
) -> None:
    _git(repo, "update-ref", "refs/remotes/origin/main", "main")
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    tree = _worktree(repo, tmp_path)
    assert (
        BranchStatus.unsaved(WorkerCheckout(repo, tree, "work")).base == "origin/main"
    )


@pytest.mark.subprocess
def test_a_repository_whose_head_names_no_branch_has_no_default(
    repo: Path, tmp_path: Path
) -> None:
    tree = _worktree(repo, tmp_path)
    _git(repo, "checkout", "-q", "--detach")
    with pytest.raises(ValueError, match="no default branch"):
        BranchStatus.unsaved(WorkerCheckout(repo, tree, "work"))


@pytest.mark.subprocess
def test_a_missing_or_empty_directory_is_clean(tmp_path: Path) -> None:
    project = tmp_path
    assert BranchStatus.checkout_state(project, tmp_path / "gone") == (False, ())
    empty = tmp_path / "empty"
    empty.mkdir()
    assert BranchStatus.checkout_state(tmp_path, empty) == (False, ())


@pytest.mark.subprocess
def test_a_directory_with_files_and_no_git_link_is_an_error(tmp_path: Path) -> None:
    held = tmp_path / "held"
    held.mkdir()
    (held / "mine.txt").write_text("x")
    with pytest.raises(ValueError, match="holds files git cannot read"):
        BranchStatus.checkout_state(tmp_path, held)


@pytest.mark.subprocess
def test_ignored_files_are_listed_apart_from_edits(repo: Path, tmp_path: Path) -> None:
    (repo / ".gitignore").write_text("*.log\n")
    _git(repo, "add", ".gitignore")
    _git(repo, *_IDENT, "commit", "-q", "-m", "ignore")
    tree = _worktree(repo, tmp_path)
    (tree / "run.log").write_text("x")
    assert BranchStatus.checkout_state(repo, tree) == (False, ("run.log",))
    (tree / "edit.txt").write_text("x")
    assert BranchStatus.checkout_state(repo, tree) == (True, ("run.log",))
