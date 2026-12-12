"""The refusals a vendored deposit raises for a file or an inventory it cannot trust."""

from __future__ import annotations

__all__ = ["VendoredCollisionError", "VendoredInventoryError"]


class VendoredCollisionError(ValueError):
    """A path vox ships is occupied by a file the inventory does not list."""


class VendoredInventoryError(ValueError):
    """The vendored inventory cannot be read or lists a name vox may not own."""
