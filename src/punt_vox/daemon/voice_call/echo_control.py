"""The echo protection a live call's request declares."""

from __future__ import annotations

from typing import Literal

__all__ = ["EchoControl"]

# The caller wears a headset, or the system cancels the speaker's echo before
# it reaches the microphone. A request declaring neither is refused.
type EchoControl = Literal["headset", "aec"]
