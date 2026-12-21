"""Typed worker identity, lifecycle state and durable report."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, cast, final

if TYPE_CHECKING:
    from punt_vox.daemon.workers.types import RetireReport, WorkerPayload

__all__ = ["WorkerRecord", "WorkerState"]

type WorkerState = Literal["starting", "ready", "exited", "stopped"]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class WorkerRecord:
    """An immutable lifecycle checkpoint; transitions replace the whole value."""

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
    # PY-TS-14: a read-only snapshot with an open, harness-specific JSON schema.
    last_report: Mapping[str, object]

    def __post_init__(self) -> None:
        """Detach the snapshot so callers cannot mutate the stored checkpoint."""
        object.__setattr__(
            self, "last_report", MappingProxyType(deepcopy(dict(self.last_report)))
        )

    @property
    def launch_failed(self) -> bool:
        """Return whether the launch rolled back with an error."""
        return "launch_error" in self.last_report

    @property
    def cleanup_error(self) -> object:
        """Return the recorded harness cleanup failure name, or None."""
        return self.last_report.get("cleanup_error")

    @property
    def pane_stop_owed(self) -> bool:
        """Return whether a retire still owes the provider a pane stop."""
        return self.last_report.get("pane_stop_pending") is True

    def with_cleanup_error(self, name: str) -> WorkerRecord:
        """Record that harness cleanup failed with exception *name*."""
        return replace(self, last_report={**self.last_report, "cleanup_error": name})

    def pane_stopped(self) -> WorkerRecord:
        """Record that the owed pane stop ran."""
        report = dict(self.last_report)
        del report["pane_stop_pending"]
        return replace(self, last_report=report)

    def payload(self) -> WorkerPayload:
        """Expose JSON-compatible data only when crossing a serialization edge."""
        return {
            "id": self.id,
            "provider": self.provider,
            "harness": self.harness,
            "session": self.session,
            "project": self.project,
            "worktree": self.worktree,
            "branch": self.branch,
            "task": self.task,
            "state": self.state,
            "created_at": self.created_at,
            "last_report": deepcopy(dict(self.last_report)),
        }

    def public(self) -> WorkerPayload:
        """Expose report excerpts without the internal tool history checkpoint."""
        report = deepcopy(dict(self.last_report))
        report.pop("tool_history_checkpoint", None)
        return {**self.payload(), "last_report": report}

    def retirement(self) -> RetireReport:
        """Name what a completed retire did, as the discard recorded it."""
        steps = cast("list[object]", self.last_report.get("discard_steps", []))
        done = list(map(str, steps))
        return {"id": self.id, "steps": [*done, "registry record cleared"]}

    def retire(self) -> WorkerRecord:
        """Record confirmed death without running harness cleanup."""
        return replace(
            self,
            state="exited",
            last_report={
                **self.last_report,
                "cleanup_pending": True,
                "pane_stop_pending": True,
            },
        )
