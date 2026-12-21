"""What a client asks of ``worker_start``: a task, a project, and how to run it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import final

__all__ = ["WorkerStart"]


@final
@dataclass(frozen=True, slots=True)
class WorkerStart:
    """The request to start one worker in an allowlisted project."""

    task: str
    project: str
    provider: str = "tmux"
    harness: str = "claude"
