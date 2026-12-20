"""The ``PartSizes`` protocol -- where an album's part files are measured.

The ``music get`` value objects size each part through this role, so the domain
never touches the filesystem; the daemon passes the album directory's
containment root, which validates every name before it stats anything.
"""

from __future__ import annotations

from typing import Protocol

__all__ = ["PartSizes"]


class PartSizes(Protocol):
    """Measure a part file by its bare name inside one album directory."""

    def regular_file_size(self, name: str) -> int:
        """Return the byte count of the regular file ``name``.

        Raises:
            ValueError: If the name is unsafe or not a regular file.
            FileNotFoundError: If the file does not exist.
        """
        ...
