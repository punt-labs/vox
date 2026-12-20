"""What the guide check needs to know about the repository's enablement markers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["EnablementReading"]


class EnablementReading(Protocol):
    """What the enablement markers decided, as EffectiveEnablement reports it."""

    @property
    def on(self) -> bool:
        """Return whether vox is on in the repository."""
        ...

    @property
    def status(self) -> str:
        """Return the name of the state the markers resolved to."""
        ...

    @property
    def deciding_file(self) -> Path | None:
        """Return the marker that decided; ``None`` when no marker exists."""
        ...

    @property
    def shared_guide_loads(self) -> bool:
        """Return whether the shared guide loads though vox is off."""
        ...
