"""Where a Part's file is said to live: an album directory and an untrusted name.

The file name comes from a saved album's manifest, so it is not trusted. A
``PartLocation`` only names the pair; the adapter that opens the file checks
that the name is a regular file directly inside the album directory first.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["PartLocation"]


@final
@dataclass(frozen=True, slots=True)
class PartLocation:
    """A Part's album directory (trusted) and its manifest file name (untrusted)."""

    album_dir: Path
    file: str
