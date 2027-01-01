"""A retire never deletes work nobody saved, whatever the client or a restart does.

Every test here runs real git against a real repository: the defects these
guard against hide behind mocked git.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from test_finished import _commit, _finished, _git
from test_workers import FakeWorkerProvider, TrivialProfile, _registry

from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.workers.actor import WorkerActor
from punt_vox.daemon.workers.branch_status import BranchStatus
from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.discard import WorkerDiscard
from punt_vox.daemon.workers.finished import FinishedWorkers
from punt_vox.daemon.workers.git_failure import DiscardError, WorktreeInUseError
from punt_vox.daemon.workers.model import WorkerRecord
from punt_vox.daemon.workers.registry import WorkerRegistry
from punt_vox.daemon.workers.retirement import WorkerCleanupQueue
from punt_vox.daemon.workers.start_request import WorkerStart
from punt_vox.daemon.workers.unsaved_work import UnsavedWork
from punt_vox.daemon.workers.worker_checkout import WorkerCheckout
from punt_vox.daemon.workers.worktrees import WorkerWorktrees

pytestmark = pytest.mark.subprocess

_IDENT = ("-c", "user.email=t@t", "-c", "user.name=t")


def _kept(worktree: str, name: str) -> bool:
    return (Path(worktree) / name).exists()


def test_a_commit_on_a_detached_head_refuses_the_retire(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _git(tree, "checkout", "-q", "--detach")
    _commit(tree, "detached.txt")

    with pytest.raises(ValueError, match=r"1 commit not in main"):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "detached.txt")
    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_a_commit_on_another_branch_of_the_worktree_refuses_the_retire(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _git(tree, "switch", "-q", "-c", "feature")
    _commit(tree, "feature.txt")

    with pytest.raises(ValueError, match=r"1 commit not in main"):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "feature.txt")
    registry.shutdown()


def test_a_git_ignored_file_refuses_the_retire_and_is_named(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path, gitignore=".tmp/\n")
    notes = Path(worker.worktree) / ".tmp" / "notes.md"
    notes.parent.mkdir()
    notes.write_text("findings\n")

    with pytest.raises(ValueError, match=r"git-ignored files.*\.tmp/.*--force"):
        registry.finishing.retire(worker.id)
    assert notes.read_text() == "findings\n"

    registry.finishing.retire(worker.id, mode=DiscardMode.FORCE)
    assert not Path(worker.worktree).exists()
    registry.shutdown()


def test_an_untracked_file_refuses_even_when_git_is_set_to_hide_untracked_files(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _git(tmp_path, "config", "status.showUntrackedFiles", "no")
    (Path(worker.worktree) / "new.txt").write_text("new\n")

    with pytest.raises(ValueError, match="uncommitted changes"):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "new.txt")
    registry.shutdown()


def test_a_checkout_whose_git_entry_was_pruned_is_unknown_not_clean(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "edit.txt").write_text("precious\n")
    shutil.rmtree(tmp_path / ".git" / "worktrees")

    with pytest.raises(ValueError, match=r"holds files git cannot read|holds no entry"):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "edit.txt")
    assert [w.id for w in registry.list()] == [worker.id]
    registry.shutdown()


def test_a_checkout_with_no_git_link_but_files_is_unknown_not_clean(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "edit.txt").write_text("precious\n")
    (Path(worker.worktree) / ".git").unlink()

    with pytest.raises(ValueError, match="holds files git cannot read"):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "edit.txt")
    registry.shutdown()


def test_a_commit_that_reached_only_another_branch_is_not_merged(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _commit(Path(worker.worktree))
    _git(tmp_path, "branch", "master")
    _git(tmp_path, *_IDENT, "checkout", "-q", "master")
    _git(tmp_path, *_IDENT, "merge", "-q", worker.branch)
    _git(tmp_path, "checkout", "-q", "main")

    with pytest.raises(ValueError, match=r"1 commit not in main"):
        registry.finishing.retire(worker.id)

    registry.shutdown()


def test_a_repository_with_no_default_branch_refuses_unless_forced(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _git(tmp_path, "checkout", "-q", "--detach")

    with pytest.raises(ValueError, match="no default branch"):
        registry.finishing.retire(worker.id)
    assert Path(worker.worktree).is_dir()

    registry.finishing.retire(worker.id, mode=DiscardMode.FORCE)
    assert not Path(worker.worktree).exists()
    registry.shutdown()


def test_a_failed_retire_does_not_let_an_ordinary_stop_delete_the_work(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _commit(Path(worker.worktree))
    with pytest.raises(ValueError, match="1 commit not in main"):
        registry.finishing.retire(worker.id)

    registry.stop(worker.id)

    assert _kept(worker.worktree, "work.txt")
    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def _flaky_first_discard(calls: list[bool]) -> object:
    real = WorkerWorktrees.discard

    def discard(
        self: WorkerWorktrees,
        project: Path,
        worktree: Path,
        worker_id: str,
        *,
        force: bool = False,
        launched: bool = True,
    ) -> list[str]:
        calls.append(force)
        if len(calls) == 1:
            failing = DiscardError()
            failing.attempt("branch", _boom)
            raise failing
        return real(self, project, worktree, worker_id, force=force, launched=launched)

    return discard


def _boom() -> None:
    raise OSError("boom")


def test_force_is_spent_by_its_attempt_and_never_reaches_a_later_stop(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "precious.txt").write_text("edit\n")
    calls: list[bool] = []
    with patch.object(WorkerWorktrees, "discard", _flaky_first_discard(calls)):
        job = registry.finishing.request(worker.id, mode=DiscardMode.FORCE)
        assert job is not None
        job.result()
        # The client went away here: conclude never ran.
        registry.stop(worker.id)
        deadline = time.monotonic() + 5
        while not registry.cleanup_idle() and time.monotonic() < deadline:
            time.sleep(0.05)

    # The failed forced retire is the person's: a stop never retries it.
    assert calls == [True]
    assert _kept(worker.worktree, "precious.txt")
    registry.shutdown()


def test_a_forced_request_that_never_ran_is_not_run_forced_after_a_restart(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "precious.txt").write_text("edit\n")
    registry.shutdown()  # the daemon dies before the queued job runs
    assert registry.finishing.request(worker.id, mode=DiscardMode.FORCE) is None

    restarted = _registry(tmp_path, FakeWorkerProvider(), WorkerWorktrees())
    deadline = time.monotonic() + 5
    while not restarted.cleanup_idle() and time.monotonic() < deadline:
        time.sleep(0.05)
    restarted.stop(worker.id)

    assert _kept(worker.worktree, "precious.txt")
    restarted.shutdown()


def test_work_added_after_the_retire_was_admitted_refuses_the_discard(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    reached = threading.Event()
    go = threading.Event()
    real = WorkerDiscard.run

    def paused(
        record: object, policy: object, *, mode: DiscardMode = DiscardMode.AUTOMATIC
    ) -> object:
        reached.set()
        assert go.wait(5)
        return real(record, policy, mode=mode)  # type: ignore[arg-type]

    with patch.object(WorkerDiscard, "run", paused):
        job = registry.finishing.request(worker.id)
        assert job is not None
        assert reached.wait(5)
        _commit(Path(worker.worktree), "late.txt")
        (Path(worker.worktree) / "late-edit.txt").write_text("edit\n")
        go.set()
        job.result()

    with pytest.raises(ValueError, match="1 commit not in main"):
        registry.finishing.conclude(worker.id)
    assert _kept(worker.worktree, "late.txt")
    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_a_commit_that_lands_after_the_worktree_went_keeps_the_branch(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    real = WorkerWorktrees._remove_tree

    def remove_then_commit(worktree: Path, *, force: bool) -> None:
        real(worktree, force=force)
        tree = _git(tmp_path, "rev-parse", f"{worker.branch}^{{tree}}")
        sha = _git(
            tmp_path, *_IDENT, "commit-tree", tree, "-p", worker.branch, "-m", "late"
        )
        _git(tmp_path, "update-ref", f"refs/heads/{worker.branch}", sha)

    with (
        patch.object(WorkerWorktrees, "_remove_tree", staticmethod(remove_then_commit)),
        pytest.raises(ValueError, match=r"1 commit.*not in main.*kept"),
    ):
        registry.finishing.retire(worker.id)

    assert _git(tmp_path, "branch", "--list", worker.branch)
    assert not Path(worker.worktree).exists()
    registry.shutdown()


def test_force_waits_for_the_cleanup_job_parked_behind_a_running_one(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "scratch.txt").write_text("edit\n")
    running = threading.Event()
    release = threading.Event()

    def hold() -> None:
        running.set()
        assert release.wait(5)

    queue = registry._retirement._executor
    assert queue.submit(worker.id, hold) is not None
    assert running.wait(5)

    job = registry.finishing.request(worker.id, mode=DiscardMode.FORCE)
    registry.request_stop(worker.id)  # an ordinary stop lands on the same lane
    assert job is not None
    assert not job.done()
    with pytest.raises(ValueError, match="has not run yet"):
        registry.finishing.conclude(worker.id)

    release.set()
    job.result()
    registry.finishing.conclude(worker.id)

    assert not Path(worker.worktree).exists()
    assert registry.list() == []
    registry.shutdown()


def test_force_clears_a_worker_whose_repository_is_gone(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    shutil.move(str(tmp_path / ".git"), str(tmp_path / "moved-git"))
    (Path(worker.worktree) / "scratch.txt").write_text("edit\n")

    with pytest.raises(ValueError, match="kept"):
        registry.finishing.retire(worker.id)
    assert _kept(worker.worktree, "scratch.txt")

    record = registry.finishing.retire(worker.id, mode=DiscardMode.FORCE)

    assert not Path(worker.worktree).exists()
    steps = record.last_report["discard_steps"]
    assert isinstance(steps, list)
    assert any("no repository at" in str(step) for step in steps)
    assert registry.list() == []
    registry.shutdown()


async def test_the_report_says_what_happened_not_what_was_planned(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    shutil.rmtree(worker.worktree)
    _git(tmp_path, "worktree", "prune")

    report = await WorkerActor(registry).retire(worker.id)

    assert report["steps"] == [
        f"worktree already absent: {worker.worktree}",
        f"branch deleted: {worker.branch}",
        "registry record cleared",
    ]
    registry.shutdown()


def test_a_partial_discard_says_what_was_done_and_what_was_not(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)

    def busy(*_args: object, **_kwargs: object) -> str:
        raise OSError("branch is busy")

    with (
        patch.object(WorkerWorktrees, "_delete_branch", busy),
        pytest.raises(ValueError) as excinfo,
    ):
        registry.finishing.retire(worker.id)

    message = str(excinfo.value)
    assert "branch: OSError: branch is busy" in message
    assert "done: worktree removed" in message
    assert not Path(worker.worktree).exists()
    assert [w.id for w in registry.list()] == [worker.id]
    registry.shutdown()


async def test_list_says_unknown_when_git_cannot_answer(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    (tmp_path / ".git" / "HEAD").write_text("garbage\n")

    [listed] = await WorkerActor(registry).workers()

    assert listed["id"] == worker.id
    assert listed.get("branch_merged", "missing") is None
    assert "git" in listed.get("merge_state_error", "")
    registry.shutdown()


async def test_a_slow_probe_cannot_hold_the_listing_past_its_budget(
    tmp_path: Path,
) -> None:
    registry, _worker = _finished(tmp_path)
    live = registry.start(
        WorkerStart("live", str(tmp_path), provider="fake", harness="test")
    )
    release = threading.Event()

    def slow(record: object) -> object:
        release.wait(5)
        return None

    started = time.monotonic()
    with (
        patch.object(FinishedWorkers, "merge_state", staticmethod(slow)),
        patch.object(WorkerDeadlines, "LISTING_GIT", 0.2),
    ):
        listed = await WorkerActor(registry).workers()
    elapsed = time.monotonic() - started
    release.set()

    assert elapsed < 3
    by_id = {entry["id"]: entry for entry in listed}
    assert "branch_merged" not in by_id[live.id]
    [stopped] = [e for e in listed if e["id"] != live.id]
    assert stopped.get("branch_merged", "missing") is None
    assert "did not answer" in stopped.get("merge_state_error", "")
    registry.shutdown()


def _hold_lane(
    registry: WorkerRegistry, worker_id: str
) -> tuple[threading.Event, WorkerCleanupQueue]:
    """Keep a worker's cleanup lane busy; return the release and the lane."""
    running = threading.Event()
    release = threading.Event()

    def hold() -> None:
        running.set()
        assert release.wait(5)

    queue = registry._retirement._executor
    assert queue.submit(worker_id, hold) is not None
    assert running.wait(5)
    return release, queue


def test_a_failed_launch_record_with_a_commit_is_refused_without_force(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _commit(Path(worker.worktree))
    registry._inventory.update(
        worker.id,
        lambda r: replace(r, last_report={**r.last_report, "launch_error": "x"}),
    )

    with pytest.raises(ValueError, match="1 commit not in main"):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "work.txt")
    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_an_unforced_retire_waits_for_the_job_parked_behind_a_running_one(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    release, _queue = _hold_lane(registry, worker.id)

    job = registry.finishing.request(worker.id)
    assert job is not None
    assert not job.done()
    release.set()
    job.result()
    registry.finishing.conclude(worker.id)

    assert not Path(worker.worktree).exists()
    assert registry.list() == []
    registry.shutdown()


def test_a_stop_parked_behind_a_retire_never_replaces_the_retire(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    release, queue = _hold_lane(registry, worker.id)
    ran: list[str] = []

    joined = queue.submit(worker.id, lambda: ran.append("retire"), join=True)
    assert queue.submit(worker.id, lambda: ran.append("stop")) is None
    release.set()
    assert joined is not None
    joined.result()

    assert ran == ["retire"]
    registry.shutdown()


def test_a_forced_retire_whose_thread_cannot_start_leaves_no_force_behind(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "precious.txt").write_text("edit\n")
    real = threading.Thread.start
    refused: list[bool] = []

    def start(self: threading.Thread) -> None:
        if self.name.startswith("vox-cleanup-") and not refused:
            refused.append(True)
            raise RuntimeError("can't start new thread")
        real(self)

    with patch.object(threading.Thread, "start", start):
        with pytest.raises(RuntimeError, match="can't start"):
            registry.finishing.retire(worker.id, mode=DiscardMode.FORCE)
        assert _kept(worker.worktree, "precious.txt")
        with pytest.raises(ValueError, match="uncommitted changes"):
            registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "precious.txt")
    registry.shutdown()


async def test_simultaneous_retires_each_get_their_own_outcome(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "precious.txt").write_text("edit\n")
    actor = WorkerActor(registry)

    first = asyncio.ensure_future(actor.retire(worker.id))
    forced = asyncio.ensure_future(actor.retire(worker.id, mode=DiscardMode.FORCE))
    third = asyncio.ensure_future(actor.retire(worker.id))
    outcomes = await asyncio.gather(first, forced, third, return_exceptions=True)

    assert isinstance(outcomes[0], ValueError)
    assert "uncommitted changes" in str(outcomes[0])
    assert isinstance(outcomes[1], dict)
    assert isinstance(outcomes[2], ValueError)
    assert "no such worker" in str(outcomes[2])
    assert not Path(worker.worktree).exists()
    registry.shutdown()


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_an_edit_hidden_from_status_still_refuses_the_retire(
    tmp_path: Path, flag: str
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _commit(tree, "tracked.txt")
    _git(tmp_path, "merge", "-q", worker.branch)
    _git(tree, "update-index", flag, "tracked.txt")
    (tree / "tracked.txt").write_text("hidden edit\n")
    assert _git(tree, "status", "--porcelain") == ""

    with pytest.raises(ValueError, match="uncommitted changes"):
        registry.finishing.retire(worker.id)

    assert (tree / "tracked.txt").read_text() == "hidden edit\n"
    registry.shutdown()


def test_a_commit_left_only_in_the_head_reflog_refuses_the_retire(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _git(tree, "checkout", "-q", "--detach")
    _commit(tree, "lost.txt")
    _git(tree, "checkout", "-q", worker.branch)

    with pytest.raises(ValueError, match="1 commit not in main"):
        registry.finishing.retire(worker.id)

    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_a_checkout_with_files_and_no_index_is_unknown_not_clean(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    (tree / "edit.txt").write_text("precious\n")
    gitdir = (tree / ".git").read_text().removeprefix("gitdir:").strip()
    (Path(gitdir) / "index").unlink()

    with pytest.raises(ValueError, match="holds files and no git index"):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "edit.txt")
    registry.shutdown()


def test_a_checkout_linked_to_another_repository_is_not_trusted(
    tmp_path: Path,
) -> None:
    (tmp_path / "repo").mkdir()
    registry, worker = _finished(tmp_path / "repo")
    tree = Path(worker.worktree)
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q", "-b", "main")
    _git(other, *_IDENT, "commit", "-q", "--allow-empty", "-m", "root")
    elsewhere = tmp_path / "elsewhere"
    _git(other, "worktree", "add", "-q", "-b", "e", str(elsewhere))
    (tree / "edit.txt").write_text("precious\n")
    (tree / ".git").write_text((elsewhere / ".git").read_text())

    with pytest.raises(ValueError, match="not a worktree of"):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "edit.txt")
    registry.shutdown()


def test_work_written_after_the_check_survives_the_unforced_removal(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    real = WorkerWorktrees._unregister

    def write_then_remove(
        self: WorkerWorktrees, project: Path, worktree: Path, *, force: bool
    ) -> None:
        (worktree / "late.txt").write_text("written after the check\n")
        real(self, project, worktree, force=force)

    with (
        patch.object(WorkerWorktrees, "_unregister", write_then_remove),
        pytest.raises(ValueError, match=r"kept|late"),
    ):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "late.txt")
    registry.shutdown()


def test_a_failed_unforced_removal_keeps_the_branch_and_the_git_entry(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)

    def refuse(
        self: WorkerWorktrees, project: Path, worktree: Path, *, force: bool
    ) -> None:
        (worktree / "late.txt").write_text("written after the check\n")
        raise OSError("remove refused")

    with (
        patch.object(WorkerWorktrees, "_unregister", refuse),
        pytest.raises(ValueError, match="kept"),
    ):
        registry.finishing.retire(worker.id)

    branches = _git(Path(worker.project), "branch", "--list", worker.branch)
    listed = _git(Path(worker.project), "worktree", "list", "--porcelain")
    assert worker.branch in branches
    assert worker.worktree in listed
    assert Path(worker.worktree).is_dir()
    registry.shutdown()


def test_a_tag_named_like_the_default_branch_does_not_make_work_look_merged(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _commit(tree)
    _git(tmp_path, "tag", "-f", "main", worker.branch)

    with pytest.raises(ValueError, match="1 commit not in main"):
        registry.finishing.retire(worker.id)

    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


async def test_a_cancelled_reply_still_clears_the_record_of_a_deleted_worktree(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    release, _queue = _hold_lane(registry, worker.id)
    actor = WorkerActor(registry)

    reply = asyncio.ensure_future(actor.retire(worker.id))
    await asyncio.sleep(0.2)
    reply.cancel()
    release.set()
    deadline = time.monotonic() + 5
    while registry.list() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)

    assert registry.list() == []
    assert not Path(worker.worktree).exists()
    registry.shutdown()


def test_a_failed_harness_cleanup_keeps_the_record(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    registry._inventory.update(
        worker.id,
        lambda r: replace(
            r,
            last_report={
                **r.last_report,
                "worktree_discarded": True,
                "cleanup_error": "OSError",
            },
        ),
    )

    with pytest.raises(ValueError, match="harness cleanup did not finish"):
        registry.finishing.conclude(worker.id)

    assert [w.id for w in registry.list()] == [worker.id]
    registry.shutdown()


async def test_unfinished_probes_are_reused_not_piled_up(tmp_path: Path) -> None:
    registry, _worker = _finished(tmp_path)
    release = threading.Event()
    started: list[str] = []

    def slow(record: object) -> None:
        started.append("probe")
        release.wait(5)

    with (
        patch.object(FinishedWorkers, "merge_state", staticmethod(slow)),
        patch.object(WorkerDeadlines, "LISTING_GIT", 0.1),
    ):
        actor = WorkerActor(registry)
        await actor.workers()
        await actor.workers()
        await actor.workers()
    release.set()

    assert started == ["probe"]
    registry.shutdown()


@pytest.mark.parametrize("mode", [DiscardMode.RETIRE, DiscardMode.FORCE])
def test_the_retire_budget_covers_the_git_calls_a_real_retire_makes(
    tmp_path: Path, mode: DiscardMode
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _git(tree, "checkout", "-q", "--detach")
    _commit(tree, "d.txt")
    _git(tmp_path, "update-ref", "refs/heads/main", _git(tree, "rev-parse", "HEAD"))
    _git(tree, "checkout", "-q", worker.branch)
    calls: list[list[str]] = []
    real = subprocess.run

    def counting(argv: list[str], *args: object, **kwargs: object) -> object:
        if "git" in Path(argv[0]).name:
            calls.append(list(argv))
        return real(argv, *args, **kwargs)  # type: ignore[call-overload]

    with patch.object(subprocess, "run", counting):
        registry.finishing.retire(worker.id, mode=mode)

    assert len(calls) <= WorkerDeadlines.RETIRE_GIT_CALLS, calls
    assert len(calls) * WorkerDeadlines.GIT_CALL <= WorkerDeadlines.RETIRE
    registry.shutdown()


def test_a_refused_retire_of_a_failed_launch_is_not_owed_to_a_later_stop(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _commit(Path(worker.worktree))
    registry._inventory.update(
        worker.id,
        lambda r: replace(r, last_report={**r.last_report, "launch_error": "x"}),
    )
    with pytest.raises(ValueError, match="1 commit not in main"):
        registry.finishing.retire(worker.id)

    registry.stop(worker.id)

    assert _kept(worker.worktree, "work.txt")
    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_a_locked_worktree_is_refused_and_keeps_its_git_state(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    _git(tmp_path, "worktree", "lock", worker.worktree)

    with pytest.raises(ValueError, match=r"locked|kept"):
        registry.finishing.retire(worker.id)

    gitdir = (Path(worker.worktree) / ".git").read_text().removeprefix("gitdir:")
    assert (Path(gitdir.strip()) / "HEAD").exists()
    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_a_commit_older_than_the_newest_200_reflog_entries_still_refuses(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _git(tree, "checkout", "-q", "--detach")
    _commit(tree, "lost.txt")
    for _ in range(110):
        _git(tree, "checkout", "-q", worker.branch)
        _git(tree, "checkout", "-q", "--detach", "main")
    _git(tree, "checkout", "-q", worker.branch)

    with pytest.raises(ValueError, match="1 commit not in main"):
        registry.finishing.retire(worker.id)

    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_detached_commits_count_when_the_checkout_directory_is_gone(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _git(tree, "checkout", "-q", "--detach")
    _commit(tree, "lost.txt")
    _git(tree, "checkout", "-q", worker.branch)
    shutil.rmtree(tree)

    with pytest.raises(ValueError, match="1 commit not in main"):
        registry.finishing.retire(worker.id)

    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_a_detached_commit_made_after_the_check_is_not_lost(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    real = BranchStatus.unsaved

    def commit_after_check(
        checkout: WorkerCheckout, *, launched: bool = True
    ) -> UnsavedWork:
        found = real(checkout, launched=launched)
        _git(tree, "checkout", "-q", "--detach")
        _commit(tree, "late.txt")
        _git(tree, "checkout", "-q", worker.branch)
        return found

    with (
        patch.object(BranchStatus, "unsaved", staticmethod(commit_after_check)),
        pytest.raises(ValueError, match="changed since"),
    ):
        registry.finishing.retire(worker.id)

    assert Path(worker.worktree).is_dir()
    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_a_branch_that_advanced_after_the_check_is_not_deleted(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    real = BranchStatus.commits_ahead
    calls: list[int] = []

    def advance_after_counting(
        checkout: WorkerCheckout, *, launched: bool = True
    ) -> tuple[int, str]:
        counted = real(checkout, launched=launched)
        calls.append(1)
        if len(calls) == 2:  # the count right before the branch delete
            tree = _git(tmp_path, "rev-parse", "HEAD^{tree}")
            sha = _git(
                tmp_path, *_IDENT, "commit-tree", tree, "-p", "HEAD", "-m", "late"
            )
            _git(tmp_path, "update-ref", f"refs/heads/{worker.branch}", sha)
        return counted

    with (
        patch.object(
            BranchStatus, "commits_ahead", staticmethod(advance_after_counting)
        ),
        pytest.raises(ValueError, match=r"update-ref|kept"),
    ):
        registry.finishing.retire(worker.id)

    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_a_locked_clean_worktree_is_refused_before_anything_is_touched(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    for entry in (tmp_path / ".git" / "worktrees").iterdir():
        (entry / "locked").write_text("on purpose\n")

    with pytest.raises(ValueError, match="is locked"):
        registry.finishing.retire(worker.id)

    assert Path(worker.worktree).is_dir()
    assert _git(tmp_path, "branch", "--list", worker.branch)
    assert [w.id for w in registry.list()] == [worker.id]
    registry.shutdown()


def test_an_automatic_job_never_runs_a_forced_retires_discard_on_its_terms(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "edit.txt").write_text("precious\n")
    release, _queue = _hold_lane(registry, worker.id)

    request = registry.finishing.request(worker.id, mode=DiscardMode.FORCE)
    assert request is not None
    # A stop's own job runs while the force request is pending on the record.
    registry._retirement._cleanup(
        worker.id, DiscardMode.AUTOMATIC, withhold_discard=False
    )
    assert Path(worker.worktree).is_dir()
    assert "discard_skipped" not in registry._inventory.get(worker.id).last_report
    release.set()
    request.result()
    registry.finishing.conclude(worker.id)

    assert not Path(worker.worktree).exists()
    registry.shutdown()


async def test_a_retire_arriving_during_an_active_cleanup_waits_for_its_own_job(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    release, _queue = _hold_lane(registry, worker.id)
    actor = WorkerActor(registry)

    reply = asyncio.ensure_future(actor.retire(worker.id))
    await asyncio.sleep(0.2)
    assert not reply.done()
    release.set()
    report = await asyncio.wait_for(reply, 10)

    assert report["id"] == worker.id
    assert not Path(worker.worktree).exists()
    registry.shutdown()


def _with_cleanup_owed(registry: WorkerRegistry, worker_id: str) -> None:
    registry._inventory.update(
        worker_id,
        lambda r: replace(r, last_report={**r.last_report, "cleanup_pending": True}),
    )


def test_a_failed_harness_cleanup_names_the_steps_already_done(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _with_cleanup_owed(registry, worker.id)

    with (
        patch.object(TrivialProfile, "cleanup", side_effect=OSError("no")),
        pytest.raises(
            ValueError, match=r"harness cleanup did not finish.*done:.*worktree"
        ),
    ):
        registry.finishing.retire(worker.id, mode=DiscardMode.FORCE)

    assert not Path(worker.worktree).exists()
    assert [w.id for w in registry.list()] == [worker.id]
    registry.shutdown()


def test_force_clears_a_worker_whose_harness_is_not_in_the_catalog(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _with_cleanup_owed(registry, worker.id)
    registry._inventory.update(worker.id, lambda r: replace(r, harness="gone"))

    with pytest.raises(ValueError, match=r"with --force"):
        registry.finishing.retire(worker.id)
    registry.finishing.retire(worker.id, mode=DiscardMode.FORCE)

    assert registry.list() == []
    registry.shutdown()


def test_an_automatic_job_finishing_late_never_erases_a_forced_request(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "edit.txt").write_text("precious\n")
    real = WorkerWorktrees.discard
    running = threading.Event()
    release = threading.Event()
    calls: list[bool] = []

    def slow_first(
        self: WorkerWorktrees,
        project: Path,
        worktree: Path,
        worker_id: str,
        *,
        force: bool = False,
        launched: bool = True,
    ) -> list[str]:
        calls.append(force)
        if len(calls) == 1:
            running.set()
            assert release.wait(5)
            raise WorktreeInUseError("it holds uncommitted changes")
        return real(self, project, worktree, worker_id, force=force, launched=launched)

    registry._inventory.update(
        worker.id,
        lambda r: replace(r, last_report={**r.last_report, "discard_pending": True}),
    )
    with patch.object(WorkerWorktrees, "discard", slow_first):
        registry._retirement.schedule(worker.id)
        assert running.wait(5)
        job = registry.finishing.request(worker.id, mode=DiscardMode.FORCE)
        assert job is not None
        release.set()
        job.result()
        registry.finishing.conclude(worker.id, mode=DiscardMode.FORCE)

    assert calls == [False, True]
    assert not Path(worker.worktree).exists()
    registry.shutdown()


def test_a_retire_that_failed_with_no_caller_left_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    registry, worker = _finished(tmp_path)
    actor = WorkerActor(registry)

    async def scenario() -> None:
        with patch.object(
            FinishedWorkers, "conclude", side_effect=PermissionError("denied")
        ):
            reply = asyncio.ensure_future(actor.retire(worker.id))
            await asyncio.sleep(0)
            reply.cancel()
            async with asyncio.timeout(30):
                while "PermissionError" not in caplog.text:
                    await asyncio.sleep(0.02)

    asyncio.run(scenario())
    registry.shutdown()


async def test_retiring_an_already_retired_worker_says_so(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    actor = WorkerActor(registry)
    await actor.retire(worker.id)

    with pytest.raises(ValueError, match="already retired"):
        await actor.retire(worker.id)

    registry.shutdown()


def test_a_worktree_with_initialized_submodules_is_refused_and_keeps_its_git_state(
    tmp_path: Path,
) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    _git(sub, "init", "-q", "-b", "main")
    _git(sub, *_IDENT, "commit", "-q", "--allow-empty", "-m", "sub")
    repo = tmp_path / "repo"
    repo.mkdir()
    registry, worker = _finished(repo)
    tree = Path(worker.worktree)
    _git(
        tree,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-q",
        str(sub),
        "sm",
    )
    _git(tree, *_IDENT, "commit", "-q", "-m", "add sm")
    _git(repo, "merge", "-q", "--ff-only", worker.branch)
    gitdir = (tree / ".git").read_text().removeprefix("gitdir:").strip()

    with pytest.raises(ValueError, match="initialized submodules"):
        registry.finishing.retire(worker.id)

    assert (tree / "sm" / ".git").exists()
    assert (Path(gitdir) / "modules").is_dir()
    assert _git(repo, "branch", "--list", worker.branch)
    registry.shutdown()


def _failed_launch(registry: WorkerRegistry, worker_id: str) -> None:
    registry._inventory.update(
        worker_id,
        lambda r: replace(r, last_report={**r.last_report, "launch_error": "x"}),
    )


def _admin(worktree: Path) -> Path:
    link = (worktree / ".git").read_text().removeprefix("gitdir:").strip()
    return Path(link)


@pytest.mark.parametrize("damage", ["no_link", "no_index"])
def test_a_refused_retire_of_an_unreadable_failed_launch_is_never_automatic_debt(
    tmp_path: Path, damage: str
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    (tree / "userfile").write_text("precious\n")
    _failed_launch(registry, worker.id)
    if damage == "no_link":
        (tree / ".git").unlink()
    else:
        (_admin(tree) / "index").unlink()

    with pytest.raises(ValueError, match=r"git cannot read|no git index|holds files"):
        registry.finishing.retire(worker.id)
    registry.stop(worker.id)

    assert _kept(worker.worktree, "userfile")
    registry.shutdown()


def test_a_relative_gitdir_link_still_finds_the_admin_entry(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    admin = _admin(tree)
    relative = os.path.relpath(tree / ".git", admin)
    (admin / "gitdir").write_text(relative + "\n")
    _git(tree, "checkout", "-q", "--detach")
    _commit(tree, "lost.txt")
    _git(tree, "checkout", "-q", worker.branch)

    with pytest.raises(ValueError, match="1 commit not in main"):
        registry.finishing.retire(worker.id)

    assert BranchStatus.admin_entry(tmp_path, tree) == admin
    assert _git(tmp_path, "branch", "--list", worker.branch)
    registry.shutdown()


def test_files_with_no_matching_admin_entry_are_refused(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _commit(tree, "tracked.txt")
    _git(tmp_path, "merge", "-q", "--ff-only", worker.branch)
    (_admin(tree) / "gitdir").write_text("/somewhere/else/.git\n")

    with pytest.raises(ValueError, match=r"holds no entry|not a worktree|cannot read"):
        registry.finishing.retire(worker.id)

    assert Path(worker.worktree).is_dir()
    registry.shutdown()


def test_a_sparse_checkout_is_not_mistaken_for_uncommitted_changes(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    for name in ("a", "b"):
        (tree / name).mkdir()
        _commit(tree, f"{name}/f.txt")
    _git(tmp_path, "merge", "-q", "--ff-only", worker.branch)
    _git(tree, "sparse-checkout", "set", "--cone", "a")
    assert not (tree / "b").exists()

    registry.finishing.retire(worker.id)

    assert registry.list() == []
    registry.shutdown()


def test_a_skip_worktree_file_with_other_content_than_the_index_is_refused(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _commit(tree, "tracked.txt")
    _git(tmp_path, "merge", "-q", "--ff-only", worker.branch)
    _git(tree, "update-index", "--skip-worktree", "tracked.txt")
    (tree / "tracked.txt").write_text("edited and hidden\n")

    with pytest.raises(ValueError, match="uncommitted changes"):
        registry.finishing.retire(worker.id)

    assert _kept(worker.worktree, "tracked.txt")
    registry.shutdown()


def _tracked_a_txt(
    project: Path, registry: WorkerRegistry, worker: WorkerRecord
) -> Path:
    tree = Path(worker.worktree)
    (tree / "a.txt").write_text("orig\n")
    _git(tree, "add", "a.txt")
    _git(tree, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "a")
    _git(project, "merge", "-q", "--ff-only", worker.branch)
    _failed_launch(registry, worker.id)
    return tree


def test_a_failed_launch_directory_that_is_its_own_repository_is_kept(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = _tracked_a_txt(tmp_path, registry, worker)
    (tree / "a.txt").unlink()
    _git(tmp_path, "worktree", "remove", "--force", str(tree))
    tree.mkdir()
    _git(tree, "init", "-q")

    with pytest.raises(ValueError, match=r"not a worktree|git cannot read|own repo"):
        registry.finishing.retire(worker.id)

    assert (tree / ".git").is_dir()
    registry.shutdown()


def test_a_long_merged_history_is_checked_in_one_git_call(tmp_path: Path) -> None:
    registry, _worker = _finished(tmp_path)
    sha = _git(tmp_path, "rev-parse", "refs/heads/main")
    calls: list[list[str]] = []
    real = subprocess.run

    def counting(argv: list[str], *args: object, **kwargs: object) -> object:
        if "git" in Path(argv[0]).name:
            calls.append(list(argv))
        return real(argv, *args, **kwargs)  # type: ignore[call-overload]

    with patch.object(subprocess, "run", counting):
        unmerged = BranchStatus._unmerged(tmp_path, (sha,) * 1500, ("refs/heads/main",))

    assert unmerged == 0
    assert len([c for c in calls if "rev-list" in c]) == 1
    registry.shutdown()


def test_a_restart_drops_a_persons_pending_request(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    record = registry._inventory.get(worker.id)
    pending = replace(
        record, last_report={**record.last_report, "discard_pending": "FORCE"}
    )

    assert "discard_pending" not in WorkerDiscard(pending).unrequested().last_report
    automatic = replace(
        record, last_report={**record.last_report, "discard_pending": True}
    )
    assert WorkerDiscard(automatic).unrequested() is automatic
    registry.shutdown()
