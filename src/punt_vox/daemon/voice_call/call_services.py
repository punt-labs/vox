"""What every call this daemon starts shares: workers, repositories, audio, hooks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.voice_call.contracts import (
        ProjectAllowlist,
        SessionSnapshots,
        WorkerControl,
    )

__all__ = ["CallServices"]


@dataclass(frozen=True, slots=True)
class CallServices:
    """The daemon-side services a call reads and drives."""

    workers: WorkerControl
    projects: ProjectAllowlist
    playback: PlaybackQueue
    sessions: SessionSnapshots
