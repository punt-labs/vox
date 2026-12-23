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

    def label(self) -> str:
        """Return on or off, then the status, the file that decided it, and a guide.

        The shared guide is named only when it still loads while vox is off.
        """
        return f"{('off', 'on')[self.on]} ({self._decision()}{self._guide_note()})"

    def _decision(self) -> str:
        """Return the status, with the file that decided it when one did."""
        return ", ".join(map(str, filter(None, (self.status, self.deciding_file))))

    def _guide_note(self) -> str:
        """Return the note that the shared guide loads while vox is off."""
        # True only for shared_guide_loads=True with on=False (True > False).
        still_loads = self.shared_guide_loads > self.on
        return ("", "; shared guide still loads")[still_loads]


class StateReader(Protocol):
    """Read the effective enablement of a repository from its markers."""

    def resolve(self, repo_root: Path) -> EffectiveEnablement:
        """Return the enablement the markers under *repo_root* decide."""
        ...
