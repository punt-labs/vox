"""What enablement needs from the vendored subtree, as structural interfaces.

:class:`~punt_vox.setup.enablement.RepoEnablement` depends on these, not on the
file-writing adapter :mod:`punt_vox.setup.vendored_subtree` that implements them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["VendoredFiles", "VendoredPlan"]


class VendoredPlan(Protocol):
    """A deposit planned without writing, applied once every check has passed."""

    @property
    def paths(self) -> tuple[Path, ...]:
        """Return every path the deposit may write or remove."""
        ...

    def apply(self) -> None:
        """Write the vendored files and remove what is no longer shipped."""
        ...


class VendoredFiles(Protocol):
    """The vendored files of one scope's subtree."""

    def plan(self, *, refresh: bool) -> VendoredPlan:
        """Return the deposit ``enable`` would make, writing nothing."""
        ...
