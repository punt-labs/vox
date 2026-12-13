"""Retiring a finished worker removes its worktree, its branch and its record."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.websockets import WebSocket
from test_workers import FakeWorkerProvider, _registry

from punt_vox.types_worker_deadlines import WorkerDeadlines
from punt_vox.voxd.workers.actor import WorkerActor
from punt_vox.voxd.workers.git_failure import WorktreeInUseError
from punt_vox.voxd.workers.handlers import WorkerHandlers
from punt_vox.voxd.workers.records import WorkerRecords
from punt_vox.voxd.workers.worktrees import WorkerWorktrees


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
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
    worker = registry.start("work", str(repo), provider="fake", harness="test")
    registry.stop(worker.id)
    assert _git(repo, "branch", "--list", worker.branch)

    registry.finishing.retire(worker.id)

    assert not Path(worker.worktree).exists()
    assert _git(repo, "branch", "--list", worker.branch) == ""
    assert registry.list() == []
    assert WorkerRecords(tmp_path / "workers").load() == []
    registry.shutdown()


def test_retire_clears_a_worker_that_exited_on_its_own(tmp_path: Path) -> None:
    provider = FakeWorkerProvider()
    registry = _registry(tmp_path, provider)
    worker = registry.start("work", str(tmp_path), provider="fake", harness="test")
    provider.alive = False
    assert registry.list()[0].state == "exited"

    registry.finishing.retire(worker.id)

    assert registry.list() == []
    assert not (tmp_path / "workers" / f"{worker.id}.json").exists()
    registry.shutdown()


def test_retire_refuses_a_worker_that_is_still_running(tmp_path: Path) -> None:
    registry = _registry(tmp_path, FakeWorkerProvider())
    worker = registry.start("work", str(tmp_path), provider="fake", harness="test")

    with pytest.raises(ValueError, match="stop it first"):
        registry.finishing.retire(worker.id)

    assert [w.id for w in registry.list()] == [worker.id]
    registry.shutdown()


def test_retire_refuses_an_unknown_worker(tmp_path: Path) -> None:
    registry = _registry(tmp_path, FakeWorkerProvider())
    with pytest.raises(ValueError, match="no worker"):
        registry.finishing.retire("00000000-0000-0000-0000-000000000000")
    registry.shutdown()


def test_retire_keeps_the_record_when_the_worktree_has_changes(
    tmp_path: Path,
) -> None:
    git = MagicMock(spec=WorkerWorktrees)
    registry = _registry(tmp_path, FakeWorkerProvider(), git)
    worker = registry.start("work", str(tmp_path), provider="fake", harness="test")
    registry.stop(worker.id)
    git.discard.side_effect = WorktreeInUseError(Path(worker.worktree))

    with pytest.raises(ValueError, match="worktree has changes"):
        registry.finishing.retire(worker.id)

    [survivor] = registry.list()
    assert survivor.id == worker.id
    assert survivor.last_report["discard_skipped"] == "worktree has changes"
    registry.shutdown()


async def test_worker_retire_rpc_answers_and_the_worker_is_gone(
    tmp_path: Path,
) -> None:
    registry = _registry(tmp_path, FakeWorkerProvider())
    handlers = WorkerHandlers.build(registry)
    worker = registry.start("work", str(tmp_path), provider="fake", harness="test")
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
    worker = registry.start("work", str(tmp_path), provider="fake", harness="test")
    with pytest.raises(ValueError, match="stop it first"):
        await WorkerActor(registry).retire(worker.id)
    registry.shutdown()


def test_a_retire_reply_may_outlast_a_control_reply() -> None:
    assert WorkerDeadlines.budget("retire") > WorkerDeadlines.budget("stop")
