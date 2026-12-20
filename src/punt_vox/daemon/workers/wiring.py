"""Default worker composition, separate from provider-neutral lifecycle code."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.core.config import ConfigStore
from punt_vox.core.paths import user_state_dir
from punt_vox.daemon.workers.actor import WorkerActor
from punt_vox.daemon.workers.claude import ClaudeProfile
from punt_vox.daemon.workers.cleanup_handlers import CleanupHandlers
from punt_vox.daemon.workers.policy import WorkerRepoPolicy
from punt_vox.daemon.workers.records import WorkerRecords
from punt_vox.daemon.workers.registry import WorkerRegistry
from punt_vox.daemon.workers.startup import WorkerStartup
from punt_vox.daemon.workers.tmux import TmuxWorkerProvider

if TYPE_CHECKING:
    from punt_vox.daemon.hook_sessions import HookContextStore


@final
class WorkerSubsystem:
    """Wire the first provider and profile through replaceable name lookups."""

    __slots__ = ()

    @staticmethod
    def policy() -> WorkerRepoPolicy:
        """Return the repository allowlist read from the global vox config."""
        return WorkerRepoPolicy(ConfigStore(ConfigStore.global_dir()))

    @staticmethod
    def cleanup() -> CleanupHandlers:
        """Return the holder that serves the startup cleanup report."""
        return CleanupHandlers()

    @staticmethod
    def recover(
        store: HookContextStore,
        policy: WorkerRepoPolicy,
        cleanup: CleanupHandlers,
    ) -> WorkerActor:
        """Recover durable state before sharing the actor with any RPC.

        The startup cleanup outcome is recorded on *cleanup* for the doctor.
        """
        records = WorkerRecords(user_state_dir() / "workers")
        provider = TmuxWorkerProvider()
        registry = WorkerRegistry(
            policy,
            records,
            {"tmux": provider},
            {"claude": ClaudeProfile(store)},
        )

        started = WorkerStartup.run(records, store, provider)
        cleanup.record(started.cleanup)
        registry.restore(started.records, unconfirmed=started.unconfirmed)
        return WorkerActor(registry, store)
