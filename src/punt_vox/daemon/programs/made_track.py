"""A track whose audio is on disk, and the manifest entry that records it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from punt_vox.daemon.programs.audio_file import AudioLength
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["MadeTrack"]


@final
@dataclass(frozen=True, slots=True)
class MadeTrack:
    """The audio at ``target``, made from ``prompt`` as track ``index``."""

    index: int
    target: Path
    prompt: str

    def entry(self) -> PartEntry:
        """Return the ready entry: the file, its measured length, the whole prompt."""
        return PartEntry(
            self.index,
            self.target.name,
            PartStatus.READY,
            duration_ms=AudioLength(self.target).recorded(),
            prompt=self.prompt,
        )
