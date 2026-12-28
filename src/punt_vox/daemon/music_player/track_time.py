"""Times as the window shows them."""

from __future__ import annotations

__all__ = ["clock_time"]


def clock_time(seconds: int) -> str:
    """Return ``seconds`` as ``m:ss``, or as ``h:mm:ss`` from an hour on."""
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes}:{seconds:02}"
