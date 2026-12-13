"""Seconds the daemon and its clients agree a worker operation may take."""

from __future__ import annotations

from typing import Final, final

__all__ = ["WorkerDeadlines"]


@final
class WorkerDeadlines:
    """Seconds the daemon and its clients agree a worker operation may take.

    The client's start budget must outlive the daemon's worktree deadline,
    or a start that runs to that deadline times out on the client while the
    daemon is still rolling back and never hears the spoken reason.
    """

    __slots__ = ()
    # The bounded phases of one start, in order. The client budget is their
    # sum plus a reply margin, so a start in which every phase runs to its
    # deadline still answers before the client gives up.
    #
    # `git rev-parse --show-toplevel` resolving the project.
    RESOLVE: Final = 5
    # Waiting for another worker call to release the actor; past this the
    # start is refused with the reason, since the lock is held for a whole
    # call.
    LOCK_WAIT: Final = 15
    # `git worktree add`; on a loaded machine it has taken over 20 s.
    CREATE: Final = 90
    # The provider bringing its session up and the harness settling.
    PROVIDER_START: Final = 15
    # Handing the harness its environment over the local socket.
    ENV_DELIVERY: Final = 15
    # The saved record, a provider stop on rollback, and the reply itself.
    REPLY_MARGIN: Final = 10
    START: Final = (
        RESOLVE + LOCK_WAIT + CREATE + PROVIDER_START + ENV_DELIVERY + REPLY_MARGIN
    )
    CONTROL: Final = 30
    # Every git call of a worker's worktree code is bounded at this.
    GIT_CALL: Final = 20
    # The most git calls one retire makes: the check (default branch, branch
    # and HEAD commit count with the HEAD reflog, status and index flags, the
    # ownership check), the removal (list, remove, admin entry) and the
    # branch deletion with its own commit re-check. A test counts the calls a
    # real retire makes and fails when the code outgrows this number. The
    # history check reads its commits in batches of HISTORY_BATCH and refuses
    # past HISTORY_BATCHES batches, so the count has a ceiling: 31 calls plus
    # one per batch.
    HISTORY_BATCH: Final = 200
    HISTORY_BATCHES: Final = 5
    RETIRE_GIT_CALLS: Final = 31 + HISTORY_BATCHES
    # A retire waits for the cleanup job, so its budget is every one of those
    # calls running to its bound, plus the reply margin.
    RETIRE: Final = RETIRE_GIT_CALLS * GIT_CALL + REPLY_MARGIN
    # All the merge-state probes of one listing share this; a probe still
    # running then lists as unknown so the reply fits the control budget.
    LISTING_GIT: Final = 10

    @classmethod
    def start_phases(cls) -> tuple[int, ...]:
        """Return every bounded phase of a start, in order, without the margin."""
        return (
            cls.RESOLVE,
            cls.LOCK_WAIT,
            cls.CREATE,
            cls.PROVIDER_START,
            cls.ENV_DELIVERY,
        )

    @classmethod
    def budget(cls, operation: str) -> int:
        """Return the client budget for one worker RPC."""
        budgets = {"start": cls.START, "retire": cls.RETIRE}
        return budgets.get(operation, cls.CONTROL)
