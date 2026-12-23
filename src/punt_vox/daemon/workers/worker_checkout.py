"""Name the three things every question about a worker's work is asked of."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["WorkerCheckout"]


class WorkerCheckout(NamedTuple):
    """A worker's branch and the worktree that checks it out, in its project."""

    project: Path
    worktree: Path
    branch: str
