"""The error a Claude Desktop configuration that cannot be read or written raises."""

from __future__ import annotations

from typing import final

__all__ = ["DesktopConfigError"]


@final
class DesktopConfigError(ValueError):
    """The Claude Desktop configuration cannot be read or written."""
