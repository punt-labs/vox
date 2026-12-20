"""The path-free result of one pass over abandoned worker brokers."""

from __future__ import annotations

from dataclasses import dataclass

from punt_vox.core.types.worker_cleanup import CleanupReport


@dataclass(frozen=True, slots=True)
class BrokerSweep:
    """What one pass over the abandoned brokers did, without any path."""

    failed: tuple[str, ...] = ()
    unprobed: int = 0
    cut_off: bool = False

    def report(self) -> CleanupReport:
        """Name each way the pass fell short of removing every abandoned broker."""
        lines = (
            (self.cut_off, "abandoned broker scan was cut off by the cleanup budget"),
            (
                self.unprobed > 0,
                f"{self.unprobed} abandoned broker owner(s) could not be probed",
            ),
            (bool(self.failed), self._removal_line()),
        )
        return CleanupReport(tuple(text for present, text in lines if present))

    def _removal_line(self) -> str:
        noun = "broker" if len(self.failed) == 1 else "brokers"
        reasons = ", ".join(sorted(set(self.failed)))
        return f"{len(self.failed)} abandoned {noun} could not be removed ({reasons})"
