"""Why the daemon ended a voice call, as the end line and trace name it."""

from __future__ import annotations

from typing import Literal

__all__ = ["EndReason"]

type EndReason = Literal["stop", "daemon-shutdown", "max-duration", "connect-timeout"]
