"""Retiring a finished worker removes its worktree, its branch and its record."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from _host_tools import GIT
from starlette.websockets import WebSocket
from test_workers import FakeWorkerProvider, _registry
from typer.testing import CliRunner

from punt_vox.__main__ import app
from punt_vox.cli.commands.worker_requests import WorkerRequests
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.workers.actor import WorkerActor
from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.git_failure import DiscardError, WorktreeInUseError
from punt_vox.daemon.workers.handlers import WorkerHandlers
from punt_vox.daemon.workers.records import WorkerRecords
from punt_vox.daemon.workers.start_request import WorkerStart
from punt_vox.daemon.workers.worktrees import WorkerWorktrees

if TYPE_CHECKING:
    from unittest.mock import _patch

    from punt_vox.daemon.workers.model import WorkerRecord
    from punt_vox.daemon.workers.registry import WorkerRegistry


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(exist_ok=True)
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


@pytest.mark.subprocess
def test_retire_removes_the_worktree_the_branch_and_the_record(
    tmp_path: Path,
) -> None:
    repo = tmp_path
    _init_repo(repo)
    registry = _registry(tmp_path, FakeWorkerProvider(), WorkerWorktrees())
    worker = registry.start(
        WorkerStart("work", str(repo), provider="fake", harness="test")
    )
    registry.stop(worker.id)
    assert _git(repo, "branch", "--list", worker.branch)

    registry.finishing.retire(worker.id)

    assert not Path(worker.worktree).exists()
    assert _git(repo, "branch", "--list", worker.branch) == ""
    assert registry.list() == []
    assert WorkerRecords(tmp_path / "workers").load() == []
    registry.shutdown()


@pytest.mark.subprocess
@pytest.mark.parametrize("mode", [DiscardMode.RETIRE, DiscardMode.FORCE])
def test_retire_works_for_a_project_that_is_a_linked_worktree(
    tmp_path: Path, mode: DiscardMode
) -> None:
    main, project = tmp_path / "main", tmp_path / "linked"
    _init_repo(main)
    _git(main, "worktree", "add", "-q", "-b", "feature", str(project))
    registry = _registry(project, FakeWorkerProvider(), WorkerWorktrees())
    worker = registry.start(
        WorkerStart("work", str(project), provider="fake", harness="test")
    )
    registry.stop(worker.id)

    registry.finishing.retire(worker.id, mode=mode)

    assert not Path(worker.worktree).exists()
    assert _git(main, "branch", "--list", worker.branch) == ""
    assert registry.list() == []
    registry.shutdown()


def test_retire_clears_a_worker_that_exited_on_its_own(
    tmp_path: Path, no_unsaved_work: None
) -> None:
    provider = FakeWorkerProvider()
    registry = _registry(tmp_path, provider)
    worker = registry.start(
        WorkerStart("work", str(tmp_path), provider="fake", harness="test")
    )
    provider.alive = False
    assert registry.list()[0].state == "exited"

    registry.finishing.retire(worker.id)

    assert registry.list() == []
    assert not (tmp_path / "workers" / f"{worker.id}.json").exists()
    registry.shutdown()


def test_retire_refuses_a_worker_that_is_still_running(tmp_path: Path) -> None:
    registry = _registry(tmp_path, FakeWorkerProvider())
    worker = registry.start(
        WorkerStart("work", str(tmp_path), provider="fake", harness="test")
    )

    with pytest.raises(ValueError, match="stop it first"):
        registry.finishing.retire(worker.id)

    assert [w.id for w in registry.list()] == [worker.id]
    registry.shutdown()


def test_retire_refuses_an_unknown_worker(tmp_path: Path) -> None:
    registry = _registry(tmp_path, FakeWorkerProvider())
    with pytest.raises(ValueError, match="no such worker"):
        registry.finishing.retire("00000000-0000-0000-0000-000000000000")
    registry.shutdown()


def test_retire_keeps_the_record_when_the_worktree_has_changes(
    tmp_path: Path,
    no_unsaved_work: None,
) -> None:
    git = MagicMock(spec=WorkerWorktrees)
    registry = _registry(tmp_path, FakeWorkerProvider(), git)
    worker = registry.start(
        WorkerStart("work", str(tmp_path), provider="fake", harness="test")
    )
    registry.stop(worker.id)
    held = "it holds uncommitted changes in its worktree; retire it with --force"
    git.discard.side_effect = WorktreeInUseError(held)

    with pytest.raises(ValueError, match="uncommitted changes in its worktree"):
        registry.finishing.retire(worker.id)

    [survivor] = registry.list()
    assert survivor.id == worker.id
    assert survivor.last_report["retire_skipped"] == held
    registry.shutdown()


async def test_worker_retire_rpc_answers_and_the_worker_is_gone(
    tmp_path: Path,
    no_unsaved_work: None,
) -> None:
    registry = _registry(tmp_path, FakeWorkerProvider())
    handlers = WorkerHandlers.build(registry)
    worker = registry.start(
        WorkerStart("work", str(tmp_path), provider="fake", harness="test")
    )
    registry.stop(worker.id)
    ws = AsyncMock(spec=WebSocket)

    await handlers["worker_retire"](
        {"type": "worker_retire", "id": "r", "worker_id": worker.id},
        ws,
    )

    reply = ws.send_json.call_args.args[0]
    assert reply["type"] == "worker_result"
    assert registry.list() == []
    registry.shutdown()


async def test_actor_retire_refuses_a_running_worker_with_the_reason(
    tmp_path: Path,
) -> None:
    registry = _registry(tmp_path, FakeWorkerProvider())
    worker = registry.start(
        WorkerStart("work", str(tmp_path), provider="fake", harness="test")
    )
    with pytest.raises(ValueError, match="stop it first"):
        await WorkerActor(registry).retire(worker.id)
    registry.shutdown()


def test_a_retire_reply_may_outlast_a_control_reply() -> None:
    assert WorkerDeadlines.RETIRE > WorkerDeadlines.CONTROL


def _commit(worktree: Path, name: str = "work.txt") -> None:
    (worktree / name).write_text("work\n")
    _git(worktree, "add", name)
    _git(
        worktree,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-q",
        "-m",
        name,
    )


def _finished(
    tmp_path: Path, gitignore: str = ""
) -> tuple[WorkerRegistry, WorkerRecord]:
    """A real-git registry with one stopped worker in a repo that is tmp_path."""
    _init_repo(tmp_path)
    if gitignore:
        (tmp_path / ".gitignore").write_text(gitignore)
        _git(tmp_path, "add", ".gitignore")
        _git(
            tmp_path,
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "commit",
            "-q",
            "-m",
            "ignore",
        )
    registry = _registry(tmp_path, FakeWorkerProvider(), WorkerWorktrees())
    worker = registry.start(
        WorkerStart("work", str(tmp_path), provider="fake", harness="test")
    )
    registry.stop(worker.id)
    return registry, worker


@pytest.mark.subprocess
def test_retire_refuses_an_unmerged_commit_unless_forced(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    _commit(Path(worker.worktree))

    with pytest.raises(ValueError, match=r"1 commit not in main.*--force"):
        registry.finishing.retire(worker.id)
    assert Path(worker.worktree).is_dir()
    assert _git(tmp_path, "branch", "--list", worker.branch)
    assert [w.id for w in registry.list()] == [worker.id]
    assert "discard_pending" not in registry.list()[0].last_report

    registry.finishing.retire(worker.id, mode=DiscardMode.FORCE)

    assert not Path(worker.worktree).exists()
    assert _git(tmp_path, "branch", "--list", worker.branch) == ""
    assert registry.list() == []
    registry.shutdown()


@pytest.mark.subprocess
def test_retire_refuses_uncommitted_changes_unless_forced(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    (Path(worker.worktree) / "scratch.txt").write_text("edit\n")

    with pytest.raises(ValueError, match="uncommitted changes"):
        registry.finishing.retire(worker.id)
    assert Path(worker.worktree).is_dir()

    registry.finishing.retire(worker.id, mode=DiscardMode.FORCE)
    assert not Path(worker.worktree).exists()
    registry.shutdown()


@pytest.mark.subprocess
def test_retire_names_both_kinds_of_unsaved_work(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    _commit(Path(worker.worktree))
    (Path(worker.worktree) / "scratch.txt").write_text("edit\n")
    with pytest.raises(ValueError, match="commit not in main and uncommitted"):
        registry.finishing.retire(worker.id)
    registry.shutdown()


@pytest.mark.subprocess
def test_a_commit_merged_into_the_default_branch_retires_without_force(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _commit(Path(worker.worktree))
    _git(
        tmp_path,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "merge",
        "-q",
        worker.branch,
    )

    registry.finishing.retire(worker.id)

    assert registry.list() == []
    registry.shutdown()


@pytest.mark.subprocess
async def test_list_shows_whether_a_finished_workers_branch_is_merged(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    actor = WorkerActor(registry)
    [clean] = await actor.workers()
    assert clean.get("branch_merged") is True
    assert clean.get("unmerged_commits") == 0

    _commit(Path(worker.worktree))
    [ahead] = await actor.workers()
    assert ahead.get("branch_merged") is False
    assert ahead.get("unmerged_commits") == 1
    registry.shutdown()


async def test_list_leaves_a_running_workers_merge_state_out(tmp_path: Path) -> None:
    registry = _registry(tmp_path, FakeWorkerProvider())
    registry.start(WorkerStart("work", str(tmp_path), provider="fake", harness="test"))
    [live] = await WorkerActor(registry).workers()
    assert "branch_merged" not in live
    registry.shutdown()


def test_a_failed_step_keeps_the_record_and_names_the_step(
    tmp_path: Path, no_unsaved_work: None
) -> None:
    git = MagicMock(spec=WorkerWorktrees)
    registry = _registry(tmp_path, FakeWorkerProvider(), git)
    worker = registry.start(
        WorkerStart("work", str(tmp_path), provider="fake", harness="test")
    )
    registry.stop(worker.id)
    failing = DiscardError()
    failing.attempt("branch", lambda: _raise(OSError("branch is checked out")))
    git.discard.side_effect = failing

    with pytest.raises(ValueError, match="branch"):
        registry.finishing.retire(worker.id, mode=DiscardMode.FORCE)

    [survivor] = registry.list()
    assert survivor.id == worker.id
    assert "branch: OSError: branch is checked out" in str(
        survivor.last_report["retire_error"]
    )
    assert (tmp_path / "workers" / f"{worker.id}.json").exists()
    registry.shutdown()


def _raise(exc: Exception) -> None:
    raise exc


def _cli_through_daemon(registry: WorkerRegistry) -> _patch[AsyncMock]:
    """Send each CLI request through the real worker handlers, as the daemon would."""
    handlers = WorkerHandlers.build(registry)

    async def request(operation: str, **fields: object) -> object:
        ws = AsyncMock(spec=WebSocket)
        await handlers[f"worker_{operation}"](
            {"type": f"worker_{operation}", "id": "cli", **fields}, ws
        )
        reply = ws.send_json.call_args.args[0]
        if reply["type"] == "error":
            raise VoxdProtocolError(reply["message"])
        return reply["result"]

    return patch.object(WorkerRequests, "request", side_effect=request)


@pytest.mark.subprocess
def test_the_retire_command_removes_the_worker_and_a_second_retire_says_so(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    runner = CliRunner()
    with _cli_through_daemon(registry):
        first = runner.invoke(app, ["worker", "retire", worker.id])
        second = runner.invoke(app, ["worker", "retire", worker.id])

    assert first.exit_code == 0, first.output
    report = json.loads(first.output)
    assert report["id"] == worker.id
    assert report["steps"] == [
        f"worktree removed: {worker.worktree}",
        f"branch deleted: {worker.branch}",
        "registry record cleared",
    ]
    assert not Path(worker.worktree).exists()
    assert _git(tmp_path, "branch", "--list", worker.branch) == ""
    assert not (tmp_path / "workers" / f"{worker.id}.json").exists()
    assert second.exit_code == 1
    assert "no such worker" in second.output
    registry.shutdown()


@pytest.mark.subprocess
def test_the_retire_command_refuses_unmerged_work_and_force_overrides(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    _commit(Path(worker.worktree))
    runner = CliRunner()
    with _cli_through_daemon(registry):
        refused = runner.invoke(app, ["worker", "retire", worker.id])
        forced = runner.invoke(app, ["worker", "retire", worker.id, "--force"])

    assert refused.exit_code == 1
    assert "not in main" in refused.output
    assert forced.exit_code == 0, forced.output
    assert not Path(worker.worktree).exists()
    registry.shutdown()
