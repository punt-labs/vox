"""What vox's enablement in one repository is, and the reader that decides it.

Enable, disable and purge each answer with an :class:`EffectiveEnablement`,
read afresh from the repository's markers by a :class:`StateReader`. The
reader that touches the disk is
:class:`~punt_vox.core.enablement_state.EnablementState`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "EffectiveEnablement",
    "EnablementScope",
    "EnablementStatus",
    "StateReader",
]

type EnablementScope = Literal["project", "local"]
type EnablementStatus = Literal[
    "enabled_project",
    "enabled_local",
    "disabled_local",
    "opted_out",
    "dormant",
    "absent",
]


@dataclass(frozen=True, slots=True)
class EffectiveEnablement:
    """Result of evaluating vox's enablement markers in one repository."""

    on: bool
    status: EnablementStatus
    # None when no marker decided the state: the repository is absent or dormant.
    deciding_file: Path | None
    shared_guide_loads: bool = False


class StateReader(Protocol):
    """Read the effective enablement of a repository from its markers."""

    def resolve(self, repo_root: Path) -> EffectiveEnablement:
        """Return the enablement the markers under *repo_root* decide."""
        ...
