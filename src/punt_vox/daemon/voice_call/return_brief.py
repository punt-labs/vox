"""Select the return opener and checkpoint a call's departure boundary."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_call.away_report import AwayReport
from punt_vox.daemon.voice_call.departure_cursor import DepartureCursor
from punt_vox.daemon.voice_call.opening import CallOpening

if TYPE_CHECKING:
    from punt_vox.daemon.voice_agent.contracts import SessionOptions
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.session_block import SessionBlock
    from punt_vox.daemon.workers.types import WorkerPayload


@final
class ReturnBrief:
    """Use only the provider's curated worker snapshot, never the live event log."""

    __slots__ = ("_brief", "_covered", "_cursor", "_labels", "_session")
    _brief: CallBrief | None  # None: an unbriefed call.
    _session: SessionBlock | None  # None: a fresh call.
    _covered: dict[str, int]
    _cursor: DepartureCursor
    _labels: dict[str, str]

    def __new__(
        cls,
        path: Path,
        *,
        brief: CallBrief | None = None,
        session: SessionBlock | None = None,
    ) -> Self:
        """Bind the departure state, the brief and the session of one call."""
        self = super().__new__(cls)
        self._brief = brief
        self._session = session
        self._cursor = DepartureCursor(path)
        self._covered = {}
        self._labels = {}
        return self

    @property
    def covered(self) -> dict[str, int]:
        """Return the per-worker live stream cut."""
        return self._covered

    @property
    def labels(self) -> dict[str, str]:
        """Return the call's spoken aliases shared with worker tools."""
        return self._labels

    def options(
        self,
        workers: list[WorkerPayload],
        projects: tuple[str, ...],
        tool_ids: tuple[str, ...],
    ) -> SessionOptions:
        """Build the call prompt and opener from the same worker snapshot."""
        self._covered.update(
            (worker["id"], AwayReport.sequence(worker, "worker_seq"))
            for worker in workers
        )
        away, labels = AwayReport(self._cursor).report(workers)
        self._labels.update(
            (label.casefold(), worker_id) for label, worker_id in labels.items()
        )
        return CallOpening(
            projects, workers, brief=self._brief, session=self._session
        ).options(tool_ids, labels, away)

    def depart(self, reported: dict[str, int]) -> None:
        """Persist only baseline or submitted results, never a late snapshot."""
        self._cursor.save(reported)
