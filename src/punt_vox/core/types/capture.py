"""What one brief microphone capture measured."""

from __future__ import annotations

from dataclasses import dataclass
from typing import final

__all__ = ["CaptureWindow"]


@final
@dataclass(frozen=True, slots=True)
class CaptureWindow:
    """What one brief capture off an input device measured.

    ``peak`` is the largest absolute 16-bit sample over the window, so a
    device macOS has silenced (no privacy grant for the daemon's process)
    reports ``peak == 0`` while still opening without error. ``overflows``
    counts the callbacks PortAudio ran late, each of which dropped audio
    before it; a loaded host shows here.
    """

    sample_rate_hz: int
    peak: int
    samples: int
    overflows: int

    @property
    def delivered(self) -> bool:
        """Return whether the device delivered any samples at all.

        A stream that opens but delivers nothing in the window is a device
        or driver that is not producing, not one that is silenced; the two
        need different advice.
        """
        return self.samples > 0

    @property
    def signal(self) -> bool:
        """Return whether any non-zero sample arrived."""
        return self.peak > 0
