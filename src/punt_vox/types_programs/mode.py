"""The playback state a status reports: off, or playing a program."""

from __future__ import annotations

from enum import StrEnum

__all__ = ["Mode"]


class Mode(StrEnum):
    """Whether the daemon is playing a program.

    Playback only: how far creation has got is not a playback state, so no
    member says anything about tracks being made. A paused program is still
    ``playing``; the status carries the pause as its own flag.
    """

    OFF = "off"
    PLAYING = "playing"
