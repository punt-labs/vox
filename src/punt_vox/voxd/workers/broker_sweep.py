"""The path-free result of one pass over abandoned worker brokers."""

from __future__ import annotations

from dataclasses import dataclass

from punt_vox.types_worker_cleanup import CleanupReport


@dataclass(frozen=True, slots=True)
class BrokerSweep:
    """What one pass over the abandoned brokers did, without any path."""

    failed: tuple[str, ...] = ()
    unchecked: int = 0
    candidates: int = 0

    def report(self) -> CleanupReport:
        """Name each way the pass fell short of removing every abandoned broker."""
        problems: list[str] = []
        if self.unchecked:
            problems.append(
                f"{self.unchecked} of {self.candidates} abandoned broker candidates "
                "were not checked (budget ran out or owner could not be probed)"
            )
        if self.failed:
            noun = "broker" if len(self.failed) == 1 else "brokers"
            reasons = ", ".join(sorted(set(self.failed)))
            problems.append(
                f"{len(self.failed)} abandoned {noun} could not be removed ({reasons})"
            )
        return CleanupReport(tuple(problems))
