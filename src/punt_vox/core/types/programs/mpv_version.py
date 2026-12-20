"""The pinned minimum mpv version, shared by the daemon's player and ``doctor``."""

from __future__ import annotations

__all__ = ["MPV_MIN_VERSION"]

MPV_MIN_VERSION: tuple[int, int, int] = (0, 35, 0)
"""The lowest mpv whose JSON-IPC command set and ``end-file`` reasons the
player relies on. ``doctor`` fails a too-old mpv against this."""
