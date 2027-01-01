"""A launch that never started leaves no worktree and no branch behind."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from _host_tools import GIT

from punt_vox.daemon.workers.branch_status import BranchStatus
from punt_vox.daemon.workers.git_failure import DiscardError, WorktreeInUseError
from punt_vox.daemon.workers.worker_checkout import WorkerCheckout
from punt_vox.daemon.workers.worktrees import WorkerWorktrees

pytestmark = pytest.mark.subprocess


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(
        repo,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "root",
    )
    return repo


def test_discard_removes_the_worker_worktree_and_branch(
    repo: Path, tmp_path: Path
) -> None:
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    WorkerWorktrees().create(repo, worktree, f"vox-worker/{worker_id}")
    assert worktree.is_dir()
    WorkerWorktrees().discard(repo, worktree, worker_id)
    assert not worktree.exists()
    assert _git(repo, "branch", "--list", f"vox-worker/{worker_id}") == ""
    assert "worktree" not in _git(repo, "worktree", "list").split("\n", 1)[1:]


def test_discard_with_nothing_created_is_a_no_op(repo: Path, tmp_path: Path) -> None:
    worker_id = str(uuid4())
    WorkerWorktrees().discard(
        repo, tmp_path / "workers" / worker_id / "worktree", worker_id
    )
    assert _git(repo, "branch", "--list") == "* main"


def test_discard_removes_a_half_made_worktree_directory(
    repo: Path, tmp_path: Path
) -> None:
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    worktree.mkdir(parents=True)
    (repo / "README.md").write_text("tracked\n")
    _git(repo, "add", "README.md")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "r")
    (worktree / "README.md").write_text("tracked\n")
    _git(repo, "branch", f"vox-worker/{worker_id}")
    WorkerWorktrees().discard(repo, worktree, worker_id, launched=False)
    assert not worktree.exists()
    assert _git(repo, "branch", "--list", f"vox-worker/{worker_id}") == ""


@pytest.mark.parametrize(
    "path",
    [
        Path("/somewhere/else/worktree"),
        Path("/workers/{id}/src"),
        Path("/workers/{id}"),
    ],
)
def test_discard_refuses_a_path_that_is_not_the_workers_own_worktree(
    tmp_path: Path, path: Path
) -> None:
    worker_id = str(uuid4())
    target = Path(str(path).replace("{id}", worker_id))
    with pytest.raises(ValueError, match="own worktree"):
        WorkerWorktrees().discard(tmp_path, target, worker_id)


def test_discard_refuses_a_malformed_worker_id(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        WorkerWorktrees().discard(tmp_path, tmp_path / "main" / "worktree", "main")


def _worktree_listing(repo: Path) -> str:
    return _git(repo, "worktree", "list", "--porcelain")


def _is_listed(repo: Path, worktree: Path) -> bool:
    listing = _worktree_listing(repo)
    return any(
        f"worktree {path}\n" in listing + "\n"
        for path in (worktree, worktree.resolve())
    )


def test_discard_leaves_a_missing_sibling_worktree_registered(
    repo: Path, tmp_path: Path
) -> None:
    """Discard never prunes the repository: another checkout whose directory is
    away for a moment (a mount, a move) keeps its registration."""
    mine, other = str(uuid4()), str(uuid4())
    my_tree = tmp_path / "workers" / mine / "worktree"
    other_tree = tmp_path / "workers" / other / "worktree"
    WorkerWorktrees().create(repo, my_tree, f"vox-worker/{mine}")
    WorkerWorktrees().create(repo, other_tree, f"vox-worker/{other}")
    shutil.rmtree(other_tree)
    WorkerWorktrees().discard(repo, my_tree, mine)
    assert not _is_listed(repo, my_tree)
    assert _is_listed(repo, other_tree)


def test_discard_unregisters_its_own_worktree_whose_directory_is_gone(
    repo: Path, tmp_path: Path
) -> None:
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    WorkerWorktrees().create(repo, worktree, f"vox-worker/{worker_id}")
    shutil.rmtree(worktree)
    WorkerWorktrees().discard(repo, worktree, worker_id)
    assert not _is_listed(repo, worktree)
    assert _git(repo, "branch", "--list", f"vox-worker/{worker_id}") == ""


def test_discard_removes_a_worktree_still_locked_from_its_creation(
    repo: Path, tmp_path: Path
) -> None:
    """A run killed at the deadline leaves git's own "initializing" lock behind."""
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    branch = f"vox-worker/{worker_id}"
    _git(
        repo,
        "worktree",
        "add",
        "--lock",
        "--reason",
        "initializing",
        "-b",
        branch,
        str(worktree),
    )
    WorkerWorktrees().discard(repo, worktree, worker_id, launched=False)
    assert not worktree.exists()
    assert not _is_listed(repo, worktree)
    probe = subprocess.run(
        [
            GIT,
            "-C",
            str(repo),
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/heads/{branch}",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 1


def test_discard_removes_a_worktree_whose_git_file_vanished(
    repo: Path, tmp_path: Path
) -> None:
    """A deadline-killed add can leave the directory without its .git file.

    git refuses to remove such a worktree ("'.git' does not exist"), so the
    admin entry under .git/worktrees and the checked-out branch would stay.
    """
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    branch = f"vox-worker/{worker_id}"
    WorkerWorktrees().create(repo, worktree, branch)
    (worktree / ".git").unlink()
    WorkerWorktrees().discard(repo, worktree, worker_id)
    assert not worktree.exists()
    assert not _is_listed(repo, worktree)
    assert not any((repo / ".git" / "worktrees").glob("*")) or not any(
        worker_id in entry.read_text()
        for entry in (repo / ".git" / "worktrees").glob("*/gitdir")
    )
    probe = subprocess.run(
        [
            GIT,
            "-C",
            str(repo),
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/heads/{branch}",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 1


def test_discard_keeps_a_worktree_with_uncommitted_changes(
    repo: Path, tmp_path: Path
) -> None:
    """A checkout edited after the launch failed is the operator's work.

    Stop promises to keep the checkout and branch, so a retried discard
    refuses one that holds changes and records the worktree as kept.
    """
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    WorkerWorktrees().create(repo, worktree, f"vox-worker/{worker_id}")
    (worktree / "patch.txt").write_text("a fix in progress\n")
    with pytest.raises(WorktreeInUseError, match="uncommitted changes"):
        WorkerWorktrees().discard(repo, worktree, worker_id)
    assert (worktree / "patch.txt").is_file()
    assert _git(repo, "branch", "--list", f"vox-worker/{worker_id}") != ""


def test_discard_removes_a_checkout_git_never_finished_populating(
    repo: Path, tmp_path: Path
) -> None:
    """A kill at the deadline can land after the .git pointer and before the
    first index write; status then lists every tracked file as deleted. That
    is the launch's debris, not an operator's edits, so the discard runs."""
    (repo / "README.md").write_text("tracked\n")
    _git(repo, "add", "README.md")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "r")
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    branch = f"vox-worker/{worker_id}"
    WorkerWorktrees().create(repo, worktree, branch)
    gitdir = (worktree / ".git").read_text().removeprefix("gitdir:").strip()
    (Path(gitdir) / "index").unlink()
    assert "D  README.md" in _git(worktree, "status", "--porcelain")
    WorkerWorktrees().discard(repo, worktree, worker_id, launched=False)
    assert not worktree.exists()
    assert not _is_listed(repo, worktree)
    assert _git(repo, "branch", "--list", branch) == ""


def test_discard_keeps_edits_in_a_worktree_linked_by_a_relative_path(
    repo: Path, tmp_path: Path
) -> None:
    """With worktree.useRelativePaths the .git pointer names the git dir
    relative to the checkout; the index probe must resolve it there, or an
    edited checkout reads as never populated and is deleted."""
    (repo / "README.md").write_text("tracked\n")
    _git(repo, "add", "README.md")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "r")
    _git(repo, "config", "worktree.useRelativePaths", "true")
    probe = tmp_path / "relative-path-probe"
    _git(repo, "worktree", "add", "--detach", "--quiet", str(probe))
    probe_link = (probe / ".git").read_text().removeprefix("gitdir:").strip()
    if Path(probe_link).is_absolute():
        pytest.skip(f"{_git(repo, '--version')} does not write relative gitdir links")

    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    WorkerWorktrees().create(repo, worktree, f"vox-worker/{worker_id}")
    link = (worktree / ".git").read_text().removeprefix("gitdir:").strip()
    assert not Path(link).is_absolute(), link
    (worktree / "README.md").write_text("edited\n")
    with pytest.raises(WorktreeInUseError):
        WorkerWorktrees().discard(repo, worktree, worker_id)
    assert (worktree / "README.md").read_text() == "edited\n"


def _unindexed_launch(repo: Path, tmp_path: Path) -> tuple[Path, str]:
    (repo / "a.txt").write_text("orig\n")
    _git(repo, "add", "a.txt")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "a")
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    _git(repo, "branch", f"vox-worker/{worker_id}")
    worktree.mkdir(parents=True)
    return worktree, worker_id


def test_an_unindexed_failed_launch_keeps_a_tracked_file_the_user_edited(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _unindexed_launch(repo, tmp_path)
    (worktree / "a.txt").write_text("USER EDIT\n")

    with pytest.raises(ValueError, match="holds files"):
        WorkerWorktrees().discard(repo, worktree, worker_id, launched=False)

    assert (worktree / "a.txt").read_text() == "USER EDIT\n"


def test_an_unindexed_failed_launch_with_the_branchs_own_files_is_debris(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _unindexed_launch(repo, tmp_path)
    (worktree / "a.txt").write_text("orig\n")

    WorkerWorktrees().discard(repo, worktree, worker_id, launched=False)

    assert not worktree.exists()


def test_a_failed_launch_directory_that_is_its_own_repository_is_kept(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _unindexed_launch(repo, tmp_path)
    _git(worktree, "init", "-q")

    with pytest.raises(ValueError, match="holds files"):
        WorkerWorktrees().discard(repo, worktree, worker_id, launched=False)

    assert (worktree / ".git").is_dir()


def _checkout_of(repo: Path, tmp_path: Path) -> tuple[Path, str]:
    (repo / "a.txt").write_text("orig\n")
    (repo / "b.txt").write_text("orig\n")
    _git(repo, "add", "a.txt", "b.txt")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "a")
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    WorkerWorktrees().create(repo, worktree, f"vox-worker/{worker_id}")
    return worktree, worker_id


def _origin_is_main(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/origin/main", "refs/heads/main")
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")


def test_a_branch_checked_out_in_the_project_is_not_deleted(
    repo: Path, tmp_path: Path
) -> None:
    _origin_is_main(repo)
    branch = "vox-worker/other"
    _git(repo, "branch", branch)
    tip = _git(repo, "rev-parse", branch)
    _git(repo, "checkout", "-q", branch)
    worktree = tmp_path / "workers" / "x" / "worktree"

    with pytest.raises(WorktreeInUseError, match="checked out"):
        WorkerWorktrees()._delete_branch(repo, worktree, branch, tip=tip, force=False)

    assert _git(repo, "branch", "--list", branch)


def test_the_comparison_never_excludes_the_branch_being_checked(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(repo, tmp_path)
    branch = f"vox-worker/{worker_id}"
    (worktree / "w.txt").write_text("work\n")
    _git(worktree, "add", "w.txt")
    _git(
        worktree, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "w"
    )
    _git(worktree, "checkout", "-q", "--detach")
    _git(repo, "checkout", "-q", branch)

    with pytest.raises(ValueError, match="default branch"):
        BranchStatus.commits_ahead(WorkerCheckout(repo, worktree, branch))


def test_a_forced_discard_without_a_repository_keeps_a_repurposed_directory(
    tmp_path: Path,
) -> None:
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    worktree.mkdir(parents=True)
    (worktree / "keep.txt").write_text("someone's\n")

    with pytest.raises(ValueError, match="not a checkout"):
        WorkerWorktrees().discard(
            tmp_path / "gone", worktree, worker_id, force=True, launched=True
        )

    assert (worktree / "keep.txt").exists()


def test_a_forced_discard_without_a_repository_keeps_what_a_symlink_points_to(
    tmp_path: Path,
) -> None:
    worker_id = str(uuid4())
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "worktree").mkdir(parents=True)
    (elsewhere / "worktree" / "keep.txt").write_text("not the worker's\n")
    (tmp_path / "workers").mkdir()
    (tmp_path / "workers" / worker_id).symlink_to(elsewhere)

    with pytest.raises(ValueError, match="not the worker's own worktree"):
        WorkerWorktrees().discard(
            tmp_path / "gone",
            tmp_path / "workers" / worker_id / "worktree",
            worker_id,
            force=True,
            launched=True,
        )

    assert (elsewhere / "worktree" / "keep.txt").exists()


def test_a_forced_discard_without_a_repository_removes_its_own_checkout(
    tmp_path: Path,
) -> None:
    worker_id = str(uuid4())
    project = tmp_path / "gone"
    worktree = tmp_path / "workers" / worker_id / "worktree"
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {project}/.git/worktrees/x\n")
    (worktree / "w.txt").write_text("work\n")

    WorkerWorktrees().discard(project, worktree, worker_id, force=True, launched=True)

    assert not worktree.exists()


def test_a_skip_worktree_file_with_a_changed_mode_is_an_edit(
    repo: Path, tmp_path: Path
) -> None:
    worktree, _ = _checkout_of(repo, tmp_path)
    _git(worktree, "update-index", "--skip-worktree", "a.txt")
    (worktree / "a.txt").chmod(0o755)

    dirty, _ignored = BranchStatus.checkout_state(repo, worktree)

    assert dirty


def test_a_skip_worktree_file_replaced_by_a_symlink_is_an_edit(
    repo: Path, tmp_path: Path
) -> None:
    worktree, _ = _checkout_of(repo, tmp_path)
    _git(worktree, "update-index", "--skip-worktree", "a.txt")
    (worktree / "a.txt").unlink()
    (worktree / "a.txt").symlink_to("b.txt")

    dirty, _ignored = BranchStatus.checkout_state(repo, worktree)

    assert dirty


def test_a_failed_removal_keeps_the_git_entry_and_branch_even_when_forced(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(repo, tmp_path)
    branch = f"vox-worker/{worker_id}"

    with (
        patch.object(WorkerWorktrees, "_unregister", side_effect=OSError("busy")),
        patch.object(WorkerWorktrees, "_remove_tree", side_effect=OSError("busy")),
        pytest.raises(DiscardError),
    ):
        WorkerWorktrees().discard(repo, worktree, worker_id, force=True)

    assert _is_listed(repo, worktree)
    assert _git(repo, "branch", "--list", branch)


@pytest.mark.parametrize("link", ["none", "elsewhere"])
def test_a_forced_discard_keeps_a_repurposed_directory(
    repo: Path, tmp_path: Path, link: str
) -> None:
    worker_id = str(uuid4())
    worktree = tmp_path / "workers" / worker_id / "worktree"
    worktree.mkdir(parents=True)
    (worktree / "keep.txt").write_text("someone's\n")
    if link == "elsewhere":
        (worktree / ".git").write_text(f"gitdir: {tmp_path}/other/.git/worktrees/x\n")

    with pytest.raises(ValueError, match="kept even with --force"):
        WorkerWorktrees().discard(repo, worktree, worker_id, force=True)

    assert (worktree / "keep.txt").exists()


def test_a_branch_checked_out_elsewhere_keeps_the_checkout(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(repo, tmp_path)
    branch = f"vox-worker/{worker_id}"
    _git(repo, "worktree", "add", "-f", str(tmp_path / "other"), branch)

    with pytest.raises(WorktreeInUseError, match="checked out"):
        WorkerWorktrees().discard(repo, worktree, worker_id)

    assert worktree.is_dir()
    assert _is_listed(repo, worktree)


def test_a_truncated_tracked_file_in_an_unindexed_launch_is_an_edit(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _unindexed_launch(repo, tmp_path)
    (worktree / "a.txt").write_text("")

    with pytest.raises(ValueError, match="holds files"):
        WorkerWorktrees().discard(repo, worktree, worker_id, launched=False)

    assert (worktree / "a.txt").exists()


def test_an_indexed_failed_launch_still_refuses_hidden_edits(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(repo, tmp_path)
    _git(worktree, "update-index", "--assume-unchanged", "a.txt")
    (worktree / "a.txt").write_text("USER EDIT\n")

    with pytest.raises(WorktreeInUseError, match="uncommitted"):
        WorkerWorktrees().discard(repo, worktree, worker_id, launched=False)

    assert (worktree / "a.txt").read_text() == "USER EDIT\n"


def test_a_dangling_origin_head_falls_back_to_the_checked_out_branch(
    repo: Path,
) -> None:
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/gone")

    refs = BranchStatus._default_refs(repo, "vox-worker/x")

    assert refs == ("refs/heads/main",)


def test_a_repository_with_no_commit_has_nothing_to_protect(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    _git(empty, "init", "-q", "-b", "main")

    commits, _base = BranchStatus.commits_ahead(
        WorkerCheckout(empty, tmp_path / "w", "vox-worker/x"), launched=False
    )

    assert commits == 0


def test_files_ignored_after_the_check_keep_the_checkout(
    repo: Path, tmp_path: Path
) -> None:
    (repo / ".gitignore").write_text(".env\n")
    _git(repo, "add", ".gitignore")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "i")
    worktree, worker_id = _checkout_of(repo, tmp_path)
    real = BranchStatus.history
    calls: list[int] = []

    def late(*args: object, **kwargs: object) -> object:
        calls.append(1)
        if len(calls) == 2:
            (worktree / ".env").write_text("SECRET=1\n")
        return real(*args, **kwargs)  # type: ignore[arg-type]

    with (
        patch.object(BranchStatus, "history", late),
        pytest.raises(WorktreeInUseError, match="gained"),
    ):
        WorkerWorktrees().discard(repo, worktree, worker_id)

    assert (worktree / ".env").exists()


def test_a_removal_that_succeeded_is_reported_though_the_admin_step_failed(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(repo, tmp_path)

    with (
        patch.object(
            WorkerWorktrees, "_remove_admin_entry", side_effect=OSError("denied")
        ),
        pytest.raises(DiscardError) as caught,
    ):
        WorkerWorktrees().discard(repo, worktree, worker_id)

    assert any(step.startswith("worktree removed") for step in caught.value.args)


def test_a_forced_fallback_that_removed_the_directory_is_reported(
    repo: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(repo, tmp_path)

    with (
        patch.object(WorkerWorktrees, "_unregister", side_effect=OSError("locked")),
        pytest.raises(DiscardError) as caught,
    ):
        WorkerWorktrees().discard(repo, worktree, worker_id, force=True)

    assert any(step.startswith("worktree removed") for step in caught.value.args)


def test_a_clean_assume_unchanged_file_is_not_an_edit(
    repo: Path, tmp_path: Path
) -> None:
    worktree, _ = _checkout_of(repo, tmp_path)
    _git(worktree, "update-index", "--assume-unchanged", "a.txt")

    dirty, _ignored = BranchStatus.checkout_state(repo, worktree)

    assert not dirty


@pytest.mark.parametrize("edit", ["content", "deleted"])
def test_an_edited_assume_unchanged_file_is_an_edit(
    repo: Path, tmp_path: Path, edit: str
) -> None:
    worktree, _ = _checkout_of(repo, tmp_path)
    _git(worktree, "update-index", "--assume-unchanged", "a.txt")
    if edit == "content":
        (worktree / "a.txt").write_text("changed\n")
    else:
        (worktree / "a.txt").unlink()

    dirty, _ignored = BranchStatus.checkout_state(repo, worktree)

    assert dirty


@pytest.fixture
def linked(repo: Path, tmp_path: Path) -> Path:
    """Return a project that is itself a linked worktree of *repo*."""
    project = tmp_path / "linked"
    _git(repo, "worktree", "add", "-q", "-b", "feature", str(project))
    return project


@pytest.mark.parametrize("force", [False, True])
def test_a_worker_of_a_linked_worktree_is_discarded(
    repo: Path, linked: Path, tmp_path: Path, force: bool
) -> None:
    worktree, worker_id = _checkout_of(linked, tmp_path)
    WorkerWorktrees().discard(linked, worktree, worker_id, force=force)
    assert not worktree.exists()
    assert _git(repo, "branch", "--list", f"vox-worker/{worker_id}") == ""
    assert _is_listed(repo, linked)


def test_a_worker_of_a_linked_worktree_goes_though_its_entry_was_pruned(
    linked: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(linked, tmp_path)
    shutil.rmtree(BranchStatus.admin_entry(linked, worktree) or tmp_path / "none")
    WorkerWorktrees().discard(linked, worktree, worker_id, force=True)
    assert not worktree.exists()


@pytest.mark.parametrize("force", [False, True])
def test_a_worker_of_a_repository_in_a_directory_named_worktrees_is_discarded(
    repo: Path, tmp_path: Path, force: bool
) -> None:
    project = repo.rename(tmp_path / "worktrees")
    worktree, worker_id = _checkout_of(project, tmp_path)
    WorkerWorktrees().discard(project, worktree, worker_id, force=force)
    assert not worktree.exists()
    assert _git(project, "branch", "--list", f"vox-worker/{worker_id}") == ""


def test_a_forced_discard_without_the_main_repository_removes_the_checkout_alone(
    repo: Path, linked: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(linked, tmp_path)
    shutil.rmtree(repo)
    done = WorkerWorktrees().discard(linked, worktree, worker_id, force=True)
    assert not worktree.exists()
    assert done[-1] == f"branch not deleted: no repository at {repo / '.git'}"


@pytest.mark.parametrize("gone", ["project", "entry", "entry and checkout"])
def test_a_forced_discard_reaches_the_main_repository_of_a_lost_linked_project(
    repo: Path, linked: Path, tmp_path: Path, gone: str
) -> None:
    worktree, worker_id = _checkout_of(linked, tmp_path)
    branch = f"vox-worker/{worker_id}"
    shutil.rmtree(linked if gone == "project" else repo / ".git/worktrees/linked")
    if gone == "entry and checkout":
        shutil.rmtree(worktree)
    done = WorkerWorktrees().discard(linked, worktree, worker_id, force=True)
    assert done[-1] == f"branch deleted: {branch}"
    assert not worktree.exists()
    assert not _is_listed(repo, worktree)
    assert _git(repo, "branch", "--list", branch) == ""


@pytest.mark.parametrize("checkout", ["whole", "empty", "missing"])
def test_a_forced_discard_of_a_lost_submodule_never_reaches_its_parent(
    repo: Path, tmp_path: Path, checkout: str
) -> None:
    project, modules = repo / "sub", repo / ".git/modules/sub"
    modules.parent.mkdir()
    _git(repo, "clone", "-q", "--separate-git-dir", str(modules), ".", "sub")
    worktree, worker_id = _checkout_of(project, tmp_path)
    branch = f"vox-worker/{worker_id}"
    _git(repo, "branch", branch)
    shutil.rmtree(modules)
    if checkout != "whole":
        shutil.rmtree(worktree)
    if checkout == "empty":
        worktree.mkdir()
    done = WorkerWorktrees().discard(project, worktree, worker_id, force=True)
    assert done[-1] == f"branch not deleted: no repository at {modules}"
    assert not worktree.exists()
    assert _git(repo, "branch", "--list", branch)


def test_a_checkout_is_kept_when_another_repository_took_the_projects_place(
    repo: Path, linked: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(linked, tmp_path)
    shutil.rmtree(linked)
    _git(tmp_path, "clone", "-q", str(repo), str(linked))
    with pytest.raises(ValueError, match="cannot be shown to belong to"):
        WorkerWorktrees().discard(linked, worktree, worker_id, force=True)
    assert (worktree / "a.txt").exists()
    assert _git(repo, "branch", "--list", f"vox-worker/{worker_id}")


def test_a_checkout_is_kept_when_nothing_says_whose_it_was(
    repo: Path, linked: Path, tmp_path: Path
) -> None:
    worktree, worker_id = _checkout_of(linked, tmp_path)
    shutil.rmtree(linked)
    _git(repo, "worktree", "prune")
    with pytest.raises(ValueError, match="cannot be shown to belong to"):
        WorkerWorktrees().discard(linked, worktree, worker_id, force=True)
    assert (worktree / "a.txt").exists()


@pytest.mark.parametrize("force", [False, True])
def test_a_checkout_of_another_repository_is_kept_from_a_linked_project(
    linked: Path, tmp_path: Path, force: bool
) -> None:
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(linked), str(other))
    worktree, worker_id = _checkout_of(other, tmp_path)
    with pytest.raises(ValueError, match=r"another repository|holds no entry"):
        WorkerWorktrees().discard(linked, worktree, worker_id, force=force)
    assert (worktree / "a.txt").exists()
