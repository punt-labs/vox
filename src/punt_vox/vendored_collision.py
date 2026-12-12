"""The refusal raised for a vendored path vox cannot prove it owns."""

from __future__ import annotations

__all__ = ["VendoredCollisionError"]


class VendoredCollisionError(ValueError):
    """A path vox ships is occupied by a file the inventory does not list."""
