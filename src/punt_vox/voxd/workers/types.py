"""Lightweight worker serialization contracts, independent of the codec."""

from __future__ import annotations

from typing import TypedDict

from punt_vox.voxd.workers.model import WorkerState

__all__ = ["WorkerPayload"]


class StoredWorker(TypedDict):
    """The fields a worker record stores and a listing carries."""

    id: str
    provider: str
    harness: str
    session: str
    project: str
    worktree: str
    branch: str
    task: str
    state: WorkerState
    created_at: str
    last_report: dict[str, object]  # PY-TS-14: extensible harness JSON at the edge.


class WorkerPayload(StoredWorker, total=False):
    """Disk/wire memento, never a live mutable worker entity.

    A listing adds ``branch_merged`` (whether every commit of a finished
    worker's branch is in the default branch) and ``unmerged_commits`` (how
    many it lacks); a record never stores them.
    """

    branch_merged: bool
    unmerged_commits: int


class RetireReport(TypedDict):
    """The steps a retire took, in order, for the person who asked."""

    id: str
    steps: list[str]
