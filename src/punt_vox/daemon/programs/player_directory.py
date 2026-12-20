"""The ``PlayerDirectory`` seam -- locate the *active* source's Part, live.

The player never binds to one fixed directory: the active source switches at
runtime (a ``play`` swaps which pool is animated, and a union replay spans
directories), so the player asks the service to :meth:`locate` each Part it
spawns. The location follows the single writer's context swap, never a
stale copy captured once at construction, and is found per track so a union
replay that spans directories locates each Part in its own album directory.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.part_location import PartLocation

__all__ = ["PlayerDirectory"]


class PlayerDirectory(Protocol):
    """Locates a Part's album directory and file for the active source (PY-DP-11)."""

    def locate(self, part: Part) -> PartLocation:
        """Return where the active source keeps ``part``, else raise.

        A union replay resolves each Part's opaque locator to a directory under
        the programs root. The file name is untrusted; the caller checks it.
        """
        ...
