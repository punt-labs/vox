"""The outcome of one file playback."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "MAX_STDERR_LEN",
    "SUSPICIOUS_ELAPSED_S",
    "PlaybackResult",
]

logger = logging.getLogger(__name__)

# Playback under 50ms is a "success" that almost certainly played nothing.
SUSPICIOUS_ELAPSED_S = 0.05

# Cap on the stderr blob we keep per playback. ffplay without -loglevel
# quiet can emit kilobytes of progress lines; we want enough for triage
# without unbounded growth in memory or log files.
MAX_STDERR_LEN = 2000


@dataclass(frozen=True, slots=True)
class PlaybackResult:
    """Outcome of a single audio playback."""

    @dataclass(frozen=True, slots=True)
    class Spawn:
        """What the player was started with: the context the log line adds."""

        size: int
        cmd: list[str]
        env_snapshot: dict[str, str]

    path: Path
    rc: int
    elapsed_s: float
    stderr: str
    ts: float = field(default_factory=time.time)
    dropped: bool = False  # True: a voice call took the output, so nothing played.

    @classmethod
    def dropped_by_call(cls, path: Path, reason: str) -> PlaybackResult:
        """Return the outcome of an item a voice call kept from playing."""
        return cls(path, -1, 0.0, reason, time.time(), dropped=True)

    @staticmethod
    def truncate_stderr(text: str) -> str:
        """Return ``text`` clipped to ``MAX_STDERR_LEN`` with head + tail kept."""
        if len(text) <= MAX_STDERR_LEN:
            return text
        half = MAX_STDERR_LEN // 2
        dropped = len(text) - MAX_STDERR_LEN
        return f"{text[:half]}\n... [truncated {dropped} bytes] ...\n{text[-half:]}"

    @property
    def ok(self) -> bool:
        """True when the player exited cleanly and actually played something.

        A clean exit that lasted under ``SUSPICIOUS_ELAPSED_S`` almost
        certainly played nothing (missing audio backend, silently dropped
        output), so it is treated as a failure for the user-facing ``play``
        command -- the same signal :meth:`log_outcome` warns on.
        """
        return self.rc == 0 and self.elapsed_s >= SUSPICIOUS_ELAPSED_S

    def failure_detail(self) -> str:
        """Raw one-line failure reason (absolute paths and all) for the log."""
        if self.rc != 0:
            base = f"player exited rc={self.rc}"
        else:
            base = f"played nothing (elapsed {self.elapsed_s:.3f}s)"
        return f"{base}: {self.stderr}" if self.stderr else base

    def log_outcome(self, spawn: PlaybackResult.Spawn) -> None:
        """Interpret this result and log at the appropriate level.

        The result bundles the file, exit code, elapsed time and stderr; the
        caller adds the *spawn* context it does not carry (size, command and
        environment), so the log line reproduces the exact invocation
        for triage.
        """
        name = self.path.name
        if self.rc != 0:
            logger.error(
                "Playback FAILED: rc=%d elapsed=%.3fs file=%s size=%d "
                "cmd=%s audio_env=%s stderr=%r",
                self.rc,
                self.elapsed_s,
                name,
                spawn.size,
                spawn.cmd,
                spawn.env_snapshot,
                self.stderr,
            )
            return

        if self.elapsed_s < SUSPICIOUS_ELAPSED_S:
            logger.warning(
                "Playback SUSPICIOUS: rc=0 but elapsed=%.4fs (<%.2fs) file=%s "
                "size=%d audio_env=%s stderr=%r -- probably played nothing",
                self.elapsed_s,
                SUSPICIOUS_ELAPSED_S,
                name,
                spawn.size,
                spawn.env_snapshot,
                self.stderr,
            )
            return

        logger.debug(
            "Playback ok: elapsed=%.3fs file=%s size=%d stderr=%r",
            self.elapsed_s,
            name,
            spawn.size,
            self.stderr,
        )
