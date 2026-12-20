"""MergeStates lists a finished worker's branch alone, within one budget."""

from __future__ import annotations

import shutil
from concurrent.futures import Future
from pathlib import Path
from typing import cast
from unittest.mock import patch

from test_finished import _commit, _finished, _git

from punt_vox.daemon.workers.finished import FinishedWorkers
from punt_vox.daemon.workers.merge_states import MergeStates
from punt_vox.daemon.workers.types import WorkerPayload
from punt_vox.daemon.workers.unsaved_work import UnsavedWork


def _payload(worker_id: str) -> WorkerPayload:
    return cast("WorkerPayload", {"id": worker_id})


def test_a_merged_branch_lists_merged_whatever_its_detached_history(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    tree = Path(worker.worktree)
    _git(tree, "checkout", "-q", "--detach")
    _commit(tree, "lost.txt")
    _git(tree, "checkout", "-q", worker.branch)

    state = FinishedWorkers.merge_state(registry._inventory.get(worker.id))

    assert state is not None
    assert state.merged
    registry.shutdown()


def test_an_unreadable_index_does_not_make_the_branch_unknown(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    admin = Path((Path(worker.worktree) / ".git").read_text().split(":", 1)[1].strip())
    (admin / "index").unlink()

    state = FinishedWorkers.merge_state(registry._inventory.get(worker.id))

    assert state is not None
    assert state.merged
    registry.shutdown()


def test_a_commit_on_the_branch_lists_as_unmerged(tmp_path: Path) -> None:
    registry, worker = _finished(tmp_path)
    _commit(Path(worker.worktree))

    state = FinishedWorkers.merge_state(registry._inventory.get(worker.id))

    assert state == UnsavedWork(1, dirty=False, base="main")
    registry.shutdown()


async def test_a_listing_annotates_a_finished_worker_and_skips_a_running_one(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    records = [registry._inventory.get(worker.id)]

    states = await MergeStates.probe(registry.finishing, records, 5.0)
    payload = states.annotate(_payload(worker.id))

    assert payload.get("branch_merged") is True
    assert "branch_merged" not in states.annotate(_payload("someone-else"))
    registry.shutdown()


async def test_a_probe_that_cannot_answer_lists_as_unknown_with_its_reason(
    tmp_path: Path,
) -> None:
    registry, worker = _finished(tmp_path)
    shutil.rmtree(tmp_path / ".git")
    records = [registry._inventory.get(worker.id)]

    with patch.object(MergeStates, "_started", {}):
        states = await MergeStates.probe(registry.finishing, records, 5.0)
    payload = states.annotate(_payload(worker.id))

    assert payload.get("branch_merged", "absent") is None
    assert "merge_state_error" in payload
    registry.shutdown()


def test_a_probe_another_listing_waits_on_is_not_cancelled() -> None:
    shared: Future[UnsavedWork | str] = Future()
    MergeStates._waiting.update(["w", "w"])

    MergeStates._release({"w": shared})
    assert not shared.cancelled()

    MergeStates._release({"w": shared})
    assert shared.cancelled()
