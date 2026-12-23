"""Everything a terminal worker still owes: harness cleanup and a discard."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.workers.cleanup import WorkerCleanup
from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.discard import WorkerDiscard

if TYPE_CHECKING:
    from punt_vox.daemon.workers.contracts import HarnessProfile
    from punt_vox.daemon.workers.markers import ReportMarkers
    from punt_vox.daemon.workers.model import WorkerRecord
    from punt_vox.daemon.workers.policy import WorkerRepoPolicy


@final
class SettledDebts:
    """The record one settlement job produced and the markers of the debts it ran.

    Folding back only those marker sets keeps a debt marked pending by a
    concurrent stop, during the job, from being overwritten by the job's
    stale snapshot.
    """

    __slots__ = ("_markers", "_mode", "_result")
    _markers: tuple[ReportMarkers, ...]
    _mode: DiscardMode
    _result: WorkerRecord

    def __new__(
        cls,
        result: WorkerRecord,
        markers: tuple[ReportMarkers, ...],
        mode: DiscardMode = DiscardMode.AUTOMATIC,
    ) -> Self:
        """Bind the settled record to the marker sets it is authoritative for."""
        self = super().__new__(cls)
        self._result = result
        self._markers = markers
        self._mode = mode
        return self

    @property
    def result(self) -> WorkerRecord:
        """The record as the debts left it."""
        return self._result

    def fold(self, record: WorkerRecord) -> WorkerRecord:
        """Copy only the markers of the debts that ran onto a newer *record*."""
        for markers in self._markers:
            if not self._superseded(markers, record, self._mode):
                record = markers.fold(record, self._result)
        return record

    @staticmethod
    def _superseded(
        markers: ReportMarkers, record: WorkerRecord, mode: DiscardMode
    ) -> bool:
        """Check whether a later request replaced the discard this job ran.

        A person's request that landed while a stop's job ran owns the
        pending marker now; this job's outcome is not its outcome.
        """
        return (
            markers is WorkerDiscard.MARKERS
            and WorkerDiscard(record).queued()
            and not WorkerDiscard(record).owed_to(mode)
        )


@final
class WorkerSettlement:
    """Run the debts one queued job settles, and fold only their markers back.

    Harness cleanup removes temporary trust state; the discard removes a
    failed launch's worktree. Both run git or the filesystem, so both belong
    on the cleanup thread, never under the actor lock.
    """

    __slots__ = ("_policy", "_profiles")
    _policy: WorkerRepoPolicy
    _profiles: dict[str, HarnessProfile]

    def __new__(
        cls, profiles: dict[str, HarnessProfile], policy: WorkerRepoPolicy
    ) -> Self:
        """Bind the harness catalog and the repository policy the debts need."""
        self = super().__new__(cls)
        self._profiles = profiles
        self._policy = policy
        return self

    @staticmethod
    def owed(record: WorkerRecord) -> bool:
        """Check whether the record still carries a debt to settle."""
        return WorkerCleanup(record).pending() or WorkerDiscard(record).queued()

    @staticmethod
    def prompt(record: WorkerRecord) -> bool:
        """Check whether every debt the record owes settles within a reply.

        Harness cleanup does; a worktree discard runs git and may not.
        """
        return not WorkerDiscard(record).queued()

    def settle(
        self, record: WorkerRecord, *, mode: DiscardMode = DiscardMode.AUTOMATIC
    ) -> SettledDebts:
        """Run whichever of harness cleanup and worktree discard is owed.

        *mode* is what the job's requester allowed the discard to do.
        """
        ran: list[ReportMarkers] = []
        if WorkerCleanup(record).pending():
            record = WorkerCleanup(record).run(self._profiles)
            ran.append(WorkerCleanup.MARKERS)
        if WorkerDiscard(record).owed_to(mode):
            record = WorkerDiscard(record).run(self._policy, mode=mode)
            ran.append(WorkerDiscard.MARKERS)
        return SettledDebts(record, tuple(ran), mode)
